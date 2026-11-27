from __future__ import annotations

import threading

BROWSER_PREFIX = "browser://"
MAX_BUFFER_BYTES = 64 * 1024
# Limits for one relay socket. firmware/gesture_stream sends about 5 KB/s (100 lines of ~50 bytes), and the
# board's USB bridge can hold back about 4 KB before passing it on, so these leave plenty of headroom.
MAX_FRAME_BYTES = 16 * 1024
MAX_BYTES_PER_S = 20_000
BURST_BYTES = 40_000


class BrowserLinkLost(OSError):
    """The browser that relayed a board's serial bytes stopped: the tab closed, the board was unplugged, or the connection dropped."""


class BrowserSerial:
    """Serial bytes that the visitor's browser reads with the Web Serial API and relays over /ws/serial/{sensor_id}.

    It offers the pyserial calls StreamReader uses (in_waiting, read, write, close), so relayed bytes go through
    the same parser, timestamp checks and clock alignment as a local COM port.
    """

    def __init__(self, timeout: float = 0.05, max_buffer_bytes: int = MAX_BUFFER_BYTES):
        self.timeout = timeout
        self.max_buffer_bytes = max_buffer_bytes
        self.buffer = bytearray()
        self.cond = threading.Condition()
        self.lost: str | None = None
        self.closed = False

    @property
    def in_waiting(self) -> int:
        with self.cond:
            return len(self.buffer)

    def read(self, size: int = 1) -> bytes:
        with self.cond:
            if self.closed:
                raise OSError("Browser link closed")
            if not self.buffer and self.lost is None:
                self.cond.wait(self.timeout)
            if not self.buffer and self.lost is not None:
                raise BrowserLinkLost(self.lost)
            chunk = bytes(self.buffer[:size])
            del self.buffer[:size]
            return chunk

    def feed(self, data: bytes) -> bool:
        """Queues relayed bytes; False once the link is lost or closed, so the relay socket should close."""
        with self.cond:
            if self.lost is not None or self.closed:
                return False
            if len(self.buffer) + len(data) > self.max_buffer_bytes:
                # The reader fell far behind. Keep what is queued (it is still read in order) and end the link
                # instead of cutting lines, which could turn two half lines into one plausible sample.
                self.lost = "The server fell behind this board's data"
                self.cond.notify_all()
                return False
            self.buffer.extend(data)
            self.cond.notify_all()
            return True

    def mark_lost(self, reason: str = "The browser stopped relaying this board's data") -> None:
        with self.cond:
            if self.lost is None:
                self.lost = reason
            self.cond.notify_all()

    def write(self, data: bytes) -> int:
        return len(data)

    def close(self) -> None:
        with self.cond:
            self.closed = True
            self.cond.notify_all()
