"""Bounded ASCII line framing across pyserial read timeouts."""


class SerialLines:
    def __init__(self, max_length=1024):
        self.max_length = max_length
        self.pending = bytearray()
        self.discarding = False

    def feed(self, data):
        lines = []
        for value in data:
            if value == 10:
                if not self.discarding:
                    try:
                        lines.append(self.pending.decode("ascii").strip())
                    except UnicodeDecodeError:
                        pass
                self.pending.clear()
                self.discarding = False
            elif not self.discarding:
                self.pending.append(value)
                if len(self.pending) > self.max_length:
                    self.pending.clear()
                    self.discarding = True
        return lines
