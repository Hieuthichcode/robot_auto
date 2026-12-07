"""Bounded manual STEP/DIR jogs for a standalone TMC2208 (1/8 stepping)."""

import threading
import time
import json
import os
import tempfile
from pathlib import Path


class PigpioStepper:
    """Finite DMA waveforms always finish with STEP low and EN high.

    No repeating PWM is left running if the web process dies. This module
    owns pigpio wave transmission; servo pulse outputs use a separate API.
    """

    def __init__(self, en_pin=23, step_pin=24, dir_pin=25, pulse_hz=400):
        if len({en_pin, step_pin, dir_pin}) != 3 or any(type(pin) is not int or not 0 <= pin <= 27 for pin in (en_pin, step_pin, dir_pin)):
            raise ValueError("EN, STEP, DIR phải là ba GPIO BCM khác nhau trong 0..27")
        if type(pulse_hz) is not int or not 50 <= pulse_hz <= 2000:
            raise ValueError("Tần số STEP phải trong 50..2000 xung/giây")
        self.en_pin, self.step_pin, self.dir_pin = en_pin, step_pin, dir_pin
        self.pulse_hz = pulse_hz
        self.pi = None
        self.waves = {}

    @staticmethod
    def _check(result):
        if result < 0:
            raise RuntimeError(f"pigpio error {result}")
        return result

    def initialize(self):
        if self.pi is not None:
            if not self.pi.connected:
                raise RuntimeError("Mất kết nối pigpio")
            return
        import pigpio

        pi = pigpio.pi()
        if not pi.connected:
            pi.stop()
            raise RuntimeError("Chưa kết nối pigpiod; hãy kiểm tra dịch vụ pigpiod")
        self.pi = pi
        try:
            # Set the output latch before changing the pin to output mode.
            for pin, level in ((self.en_pin, 1), (self.step_pin, 0), (self.dir_pin, 0)):
                self._check(pi.write(pin, level))
                self._check(pi.set_mode(pin, pigpio.OUTPUT))
            en, step, direction = (1 << p for p in (self.en_pin, self.step_pin, self.dir_pin))
            half_us = round(500_000 / self.pulse_hz)
            count = max(1, round(self.pulse_hz * 0.1))
            for name, level in (("forward", 1), ("reverse", 0)):
                pulses = [
                    pigpio.pulse(en | (direction if level else 0), step | (0 if level else direction), 20),
                    pigpio.pulse(0, en, 1000),
                ]
                for _ in range(count):
                    pulses.extend((pigpio.pulse(step, 0, half_us), pigpio.pulse(0, step, half_us)))
                pulses.append(pigpio.pulse(en, step, 20))
                self._check(pi.wave_add_new())
                self._check(pi.wave_add_generic(pulses))
                self.waves[name] = self._check(pi.wave_create())
        except Exception:
            self.close()
            raise

    def busy(self):
        if not self.pi or not self.pi.connected:
            raise RuntimeError("Mất kết nối pigpio")
        return bool(self._check(self.pi.wave_tx_busy()))

    def burst(self, direction):
        self._check(self.pi.wave_send_once(self.waves[direction]))

    def stop(self):
        if self.pi:
            # Try every output even if one pigpio operation fails.
            errors = []
            for operation in (self.pi.wave_tx_stop,
                              lambda: self.pi.write(self.step_pin, 0),
                              lambda: self.pi.write(self.en_pin, 1)):
                try:
                    self._check(operation())
                except Exception as exc:
                    errors.append(exc)
            if errors:
                raise RuntimeError(str(errors[0]))

    def close(self):
        if self.pi:
            try:
                self.stop()
            finally:
                for wave in self.waves.values():
                    try:
                        self.pi.wave_delete(wave)
                    except Exception:
                        pass
                self.waves.clear()
                self.pi.stop()
                self.pi = None


class StepperController:
    """One operator at a time, ordered commands and a browser heartbeat lease."""

    def __init__(self, backend=None, clock=time.monotonic, timeout=0.6, settings_path=None):
        self.backend = backend or PigpioStepper()
        self.settings_path = Path(settings_path) if settings_path else None
        if self.settings_path and self.settings_path.exists():
            speed = json.loads(self.settings_path.read_text(encoding="utf-8"))["pulse_hz"]
            self._validate_speed(speed)
            self.backend.pulse_hz = speed
        self.clock = clock
        self.timeout = timeout
        self.lock = threading.RLock()
        self.clients = {}
        self.owner = None
        self.direction = "stop"
        self.deadline = 0.0
        self.error = None
        self.ready = False
        self.thread = None
        self.closed = threading.Event()

    @staticmethod
    def _validate_speed(speed):
        if type(speed) is not int or not 50 <= speed <= 2000:
            raise ValueError("Tốc độ STEP phải là số nguyên trong 50..2000 xung/giây")

    def set_speed(self, client_id, sequence, speed):
        self._validate_speed(speed)
        if type(sequence) is not int or not 0 <= sequence <= 2**53 - 1:
            raise ValueError("Số thứ tự lệnh không hợp lệ")
        with self.lock:
            if self.closed.is_set():
                raise RuntimeError("Bộ điều khiển đã đóng")
            if client_id not in self.clients:
                raise ValueError("Phiên điều khiển hết hạn; hãy tải lại trang")
            if sequence <= self.clients[client_id]:
                raise ValueError("Lệnh tốc độ đã cũ; hãy tải lại trạng thái")
            self.clients[client_id] = sequence
            if self.direction != "stop":
                raise ValueError("Hãy nhả nút và dừng động cơ trước khi đổi tốc độ")
            if self.ready:
                self.backend.close()  # Delete old finite waveforms while stopped.
                self.ready = False
            if self.settings_path:
                temporary = None
                try:
                    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.settings_path.parent,
                                                     delete=False) as output:
                        temporary = output.name
                        json.dump({"pulse_hz": speed}, output)
                        output.flush()
                        os.fsync(output.fileno())
                    os.replace(temporary, self.settings_path)
                except OSError as exc:
                    raise RuntimeError(f"Không lưu được tốc độ: {exc}") from exc
                finally:
                    if temporary and os.path.exists(temporary):
                        os.unlink(temporary)
            self.backend.pulse_hz = speed
            return self.status()

    def register(self, client_id):
        with self.lock:
            # Bound memory; old pages must reload if their record is evicted.
            if len(self.clients) >= 64:
                oldest = next((key for key in self.clients if key != self.owner), None)
                if oldest:
                    self.clients.pop(oldest)
            self.clients[client_id] = -1

    def start_worker(self):
        with self.lock:
            if self.thread is None:
                self.thread = threading.Thread(target=self._run, daemon=True, name="stepper-jog")
                self.thread.start()

    def _stop(self):
        self.direction = "stop"
        self.owner = None
        self.deadline = 0.0
        if self.ready:
            self.backend.stop()

    def command(self, client_id, sequence, direction, renew=False):
        if type(sequence) is not int or not 0 <= sequence <= 2**53 - 1:
            raise ValueError("Số thứ tự lệnh không hợp lệ")
        if direction not in ("forward", "reverse", "stop"):
            raise ValueError("Lệnh chỉ nhận forward, reverse hoặc stop")
        if type(renew) is not bool:
            raise ValueError("Giá trị heartbeat không hợp lệ")
        with self.lock:
            if self.closed.is_set():
                raise RuntimeError("Bộ điều khiển đã đóng")
            if client_id not in self.clients:
                raise ValueError("Phiên điều khiển hết hạn; hãy tải lại trang")
            if sequence <= self.clients[client_id]:
                return self.status()
            self.clients[client_id] = sequence
            if direction == "stop":
                # Any authenticated operator may stop the motor.
                if self.owner and self.owner != client_id:
                    self.clients.pop(self.owner, None)
                self._stop()
                return self.status()
            if self.owner and self.clock() >= self.deadline:
                self._stop()
            if renew and (self.owner != client_id or self.direction != direction):
                raise ValueError("Lệnh đã hết hạn; nhả nút rồi nhấn lại để chạy")
            if self.owner not in (None, client_id):
                raise ValueError("Một trang khác đang điều khiển động cơ")
            if self.error:
                raise RuntimeError(self.error)
            if not self.ready:
                try:
                    self.backend.initialize()
                    self.ready = True
                except Exception as exc:
                    raise RuntimeError(f"Không thể khởi tạo động cơ: {exc}") from exc
            if direction != self.direction:
                self._stop()
            self.owner = client_id
            self.direction = direction
            self.deadline = self.clock() + self.timeout
            return self.status()

    def tick(self):
        with self.lock:
            try:
                if self.direction == "stop":
                    return
                if self.clock() >= self.deadline:
                    self._stop()
                elif not self.backend.busy():
                    self.backend.burst(self.direction)
            except Exception as exc:
                self.error = f"Lỗi GPIO: {exc}. Khởi động lại service sau khi kiểm tra kết nối."
                try:
                    self._stop()
                except Exception:
                    pass

    def status(self):
        with self.lock:
            return {"direction": self.direction, "ready": self.ready,
                    "error": self.error, "pulse_hz": self.backend.pulse_hz,
                    "microsteps": 8}

    def stop(self):
        with self.lock:
            if self.owner:
                self.clients.pop(self.owner, None)
            self._stop()

    def unregister(self, client_ids):
        with self.lock:
            try:
                if self.owner in client_ids:
                    self._stop()
            finally:
                for client_id in client_ids:
                    self.clients.pop(client_id, None)

    def _run(self):
        while not self.closed.wait(0.01):
            self.tick()

    def close(self):
        self.closed.set()
        if self.thread:
            self.thread.join(timeout=1)
        with self.lock:
            try:
                self._stop()
            finally:
                self.backend.close()
                self.ready = False
