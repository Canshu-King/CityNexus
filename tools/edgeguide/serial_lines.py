"""Bounded serial line reader; keep partial lines across pyserial read timeouts."""
class SerialLines:
    def __init__(self, limit=2499):
        self.limit = limit
        self.pending = bytearray()
        self.discard = False

    def reset(self):
        self.pending.clear()
        self.discard = False

    def feed(self, chunk):
        # Caller provides one readline() result. It can be partial on a timeout.
        # The caller's serial read boundary is not a protocol frame boundary.
        if not chunk:
            return None
        terminated = chunk.endswith(b'\n')
        payload = chunk[:-1] if terminated else chunk
        if not self.discard:
            if len(self.pending) + len(payload) > self.limit:
                self.pending.clear()
                self.discard = True
            else:
                self.pending.extend(payload)
        if not terminated:
            return None
        result = None if self.discard else bytes(self.pending)
        self.reset()
        return result
