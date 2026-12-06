"""Hold-to-enable output on Nano A2 through the existing ESP32 serial link."""

from stepper_control import StepperController


class NanoHoldOutput:
    pulse_hz = 0

    def __init__(self, control_link):
        self.link = control_link
        self.generation = None

    def initialize(self):
        status = self.link.get_status()
        if not status["trigger_ready"]:
            raise RuntimeError("ESP32 chưa sẵn sàng cho tín hiệu Nano; kiểm tra serial và nạp firmware mới")
        self.generation = status["link_generation"]

    def busy(self):
        return False

    def burst(self, direction):
        self.link.request_trigger(True, self.generation)

    def stop(self):
        self.link.request_trigger(False)

    def close(self):
        self.stop()


class HoldOutputController(StepperController):
    """Reuse ordering, exclusive ownership and the browser heartbeat lease."""

    def __init__(self, backend, **kwargs):
        super().__init__(backend, **kwargs)

    def status(self):
        with self.lock:
            return {"active": self.direction != "stop", "ready": self.ready,
                    "error": self.error, "confirmed": False, "output": "Nano A2"}

    def set_active(self, client_id, sequence, active, renew=False):
        if type(active) is not bool:
            raise ValueError("Trạng thái kích phải là true hoặc false")
        with self.lock:
            # Only an explicit new press may acquire the reconnected link.
            if (active and not renew and self.direction == "stop"
                    and type(sequence) is int
                    and sequence > self.clients.get(client_id, -1)):
                self.error = None
                self.ready = False
            return self.command(client_id, sequence, "forward" if active else "stop", renew)
