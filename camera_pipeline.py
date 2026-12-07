"""One capture, one encoder, one inference worker; every handoff keeps only latest.

Frames published by capture are immutable. Consumers must copy before drawing.
Timestamps measure age since read() completed, not sensor exposure/network latency.
"""
from collections import deque
import os
import threading
import time

import cv2


class CameraPipeline:
    def __init__(self, opener, analyze, draw):
        self.opener, self.analyze, self.draw = opener, analyze, draw
        self.width = max(160, int(os.getenv("ROBOT_PREVIEW_WIDTH", "1280")))
        self.quality = max(30, min(95, int(os.getenv("ROBOT_PREVIEW_JPEG_QUALITY", "75"))))
        self.max_fps = max(1, min(60, float(os.getenv("ROBOT_PREVIEW_FPS", "30"))))
        self.overlay_ttl = max(.1, float(os.getenv("ROBOT_DETECTION_OVERLAY_TTL", "1.5")))
        self.condition = threading.Condition()
        self.lifecycle = threading.Lock()
        self.stop_event = threading.Event()
        self.stop_event.set()
        self.threads = []
        self.sequence = 0
        self.latest = self.jpeg = self.result = None
        self.enabled = False
        self.epoch = 0
        self.error = ""
        self.capture_times, self.encode_times, self.infer_times = (deque(maxlen=180) for _ in range(3))
        self.read_ms = self.encode_ms = self.inference_ms = 0.0

    def start(self):
        with self.lifecycle:
            if not self.stop_event.is_set():
                return True
            if any(t.is_alive() for t in self.threads):
                self.error = "Camera is still stopping; retry shortly"
                return False
            try:
                camera = self.opener()
            except Exception as exc:
                self.error = str(exc)
                print(f"[Camera] Start failed: {exc}")
                return False
            with self.condition:
                self.latest = self.jpeg = self.result = None
                self.error = ""
                self.enabled = False
                self.epoch += 1
                self.read_ms = self.encode_ms = self.inference_ms = 0.0
                for times in (self.capture_times, self.encode_times, self.infer_times):
                    times.clear()
                self.stop_event = threading.Event()
            self.threads = [
                threading.Thread(target=self._capture, args=(camera,), name="camera-capture", daemon=True),
                threading.Thread(target=self._encode, name="camera-jpeg", daemon=True),
                threading.Thread(target=self._infer, name="camera-inference", daemon=True),
            ]
            for thread in self.threads:
                thread.start()
            return True

    def stop(self):
        with self.lifecycle:
            with self.condition:
                self.stop_event.set()
                self.enabled = False
                self.epoch += 1
                self.latest = self.jpeg = self.result = None
                self.condition.notify_all()
            # Capture owns release(); never release a device during read().
            deadline = time.monotonic() + 3
            for thread in self.threads:
                thread.join(max(0, deadline - time.monotonic()))
            return not any(t.is_alive() for t in self.threads)

    def set_detection(self, enabled):
        with self.condition:
            if self.enabled != bool(enabled):
                self.enabled = bool(enabled)
                self.epoch += 1
                self.result = None
                self.inference_ms = 0
                self.infer_times.clear()
                self.condition.notify_all()

    def _fail(self, exc):
        with self.condition:
            self.error = str(exc)
            self.stop_event.set()
            self.enabled = False
            self.latest = self.jpeg = self.result = None
            self.condition.notify_all()
        print(f"[Camera] Pipeline stopped: {exc}")

    def _capture(self, camera):
        failures = 0
        try:
            while not self.stop_event.is_set():
                start = time.monotonic()
                ok, frame = camera.read()
                now = time.monotonic()
                if not ok or frame is None or not frame.size:
                    failures += 1
                    if failures >= 5:
                        raise RuntimeError("USB camera stopped returning images")
                    self.stop_event.wait(.05)
                    continue
                failures = 0
                with self.condition:
                    if self.stop_event.is_set():
                        break
                    self.sequence += 1
                    self.latest = (self.sequence, now, frame)
                    self.read_ms = (now - start) * 1000
                    self.capture_times.append(now)
                    self.condition.notify_all()
        except Exception as exc:
            self._fail(exc)
        finally:
            camera.release()

    def _encode(self):
        seen = 0
        next_time = 0.0
        try:
            while not self.stop_event.is_set():
                if self.stop_event.wait(max(0, next_time - time.monotonic())):
                    break
                with self.condition:
                    self.condition.wait_for(lambda: self.stop_event.is_set() or
                                            (self.latest is not None and self.latest[0] != seen), timeout=1)
                    if self.stop_event.is_set():
                        break
                    if self.latest is None or self.latest[0] == seen:
                        continue
                    seq, captured, frame = self.latest
                    result = self._fresh_result(time.monotonic())
                    epoch = self.epoch
                seen = seq
                started = time.monotonic()
                next_time = started + 1 / self.max_fps
                if frame.shape[1] > self.width:
                    display = cv2.resize(frame, (self.width, round(frame.shape[0] * self.width / frame.shape[1])))
                else:
                    display = frame.copy()
                if result is not None:
                    self.draw(display, result[2])
                ok, data = cv2.imencode('.jpg', display, [cv2.IMWRITE_JPEG_QUALITY, self.quality])
                if not ok:
                    continue
                payload = data.tobytes()
                now = time.monotonic()
                with self.condition:
                    if self.stop_event.is_set():
                        break
                    if epoch != self.epoch:
                        continue  # Do not publish old boxes after Detect is disabled.
                    self.jpeg = (seq, captured, payload)
                    self.encode_ms = (now - started) * 1000
                    self.encode_times.append(now)
                    self.condition.notify_all()
        except Exception as exc:
            self._fail(exc)

    def _infer(self):
        seen = 0
        while not self.stop_event.is_set():
            with self.condition:
                self.condition.wait_for(lambda: self.stop_event.is_set() or
                                        (self.enabled and self.latest is not None and self.latest[0] != seen), timeout=1)
                if self.stop_event.is_set():
                    break
                if not self.enabled or self.latest is None or self.latest[0] == seen:
                    continue
                seq, captured, frame = self.latest
                epoch = self.epoch
            seen = seq
            try:
                started = time.monotonic()
                result = self.analyze(frame)
                now = time.monotonic()
                with self.condition:
                    if not self.stop_event.is_set() and self.enabled and epoch == self.epoch:
                        self.result = (seq, captured, result)
                        self.inference_ms = (now - started) * 1000
                        self.infer_times.append(now)
            except Exception as exc:
                print(f"[Camera] Inference failed: {exc}")
                with self.condition:
                    if epoch == self.epoch:
                        self.error = f"Inference: {exc}"
                        self.enabled = False
                        self.result = None
            # Yield CPU between jobs; no job queue and no repeated stale source.
            self.stop_event.wait(.01)

    def _fresh_result(self, now):
        if self.enabled and self.result and now - self.result[1] <= self.overlay_ttl:
            return self.result
        return None

    def get_jpeg(self, after=0, timeout=1):
        with self.condition:
            # A browser may retain a sequence from before the server restarted.
            if after > self.sequence:
                after = 0
            self.condition.wait_for(lambda: self.stop_event.is_set() or
                                    (self.jpeg is not None and self.jpeg[0] > after and
                                     time.monotonic() - self.jpeg[1] <= 1), timeout=timeout)
            if self.stop_event.is_set() or self.jpeg is None or self.jpeg[0] <= after:
                return None
            if time.monotonic() - self.jpeg[1] > 1:
                return None
            return self.jpeg

    @staticmethod
    def _fps(times, now):
        recent = [stamp for stamp in times if now - stamp <= 2]
        if len(recent) < 2 or now - recent[-1] > 1:
            return 0.0
        span = recent[-1] - recent[0]
        return round((len(recent) - 1) / span, 1) if span > 0 else 0.0

    def stats(self):
        with self.condition:
            now = time.monotonic()
            running = not self.stop_event.is_set()
            result = self._fresh_result(now) if running else None
            counts = result[2] if result else {}
            return {
                'camera_active': running, 'detection_enabled': self.enabled,
                'fps': self._fps(self.encode_times, now) if running else 0,
                'capture_fps': self._fps(self.capture_times, now) if running else 0,
                'inference_fps': self._fps(self.infer_times, now) if running and self.enabled else 0,
                'read_ms': round(self.read_ms, 1), 'encode_ms': round(self.encode_ms, 1),
                'inference_time': round(self.inference_ms, 1) if self.enabled else 0,
                'frame_age_ms': round((now - self.jpeg[1]) * 1000, 1) if self.jpeg else None,
                'result_age_ms': round((now - self.result[1]) * 1000, 1) if self.result else None,
                'overlay_active': result is not None,
                'frame_sequence': self.jpeg[0] if self.jpeg else None,
                'jpeg_bytes': len(self.jpeg[2]) if self.jpeg else 0,
                'plants_detected': counts.get('plants_detected', 0),
                'disease_count': counts.get('disease_count', 0),
                'healthy_count': counts.get('healthy_count', 0),
                'camera_error': self.error,
            }
