"""Latency hint for ordinary restore. Event data never supplies a window ID to the executor."""

from __future__ import annotations

import json
import socket
import time
from contextlib import contextmanager

MAX_FRAME = 2 * 1024 * 1024
MAX_BYTES_PER_WAIT = 2 * MAX_FRAME


class WindowWake:
    def __init__(self, stream):
        self.stream = stream
        self.tail = bytearray()
        self.accepted = False
        self.wakes = 0

    def disable(self):
        if self.stream is not None:
            stream, self.stream = self.stream, None
            try:
                stream.close()
            except OSError:
                pass  # cleanup of an optional hint must never mask the effect receipt
        self.tail.clear()

    @property
    def status(self):
        if self.stream is None:
            return "unavailable"
        return "accepted" if self.accepted else "awaiting-reply"

    def _chunk(self, data, app_id):
        # Accept split and coalesced frames. Consume the entire chunk before returning a hint.
        parts = data.split(b"\n")
        wake = False
        for index, part in enumerate(parts):
            if len(self.tail) + len(part) > MAX_FRAME:
                raise ValueError("oversize event")
            self.tail.extend(part)
            if index == len(parts) - 1:
                break
            frame = json.loads(self.tail)
            self.tail.clear()
            if not self.accepted:
                if frame != {"Ok": "Handled"}:
                    raise ValueError("stream unavailable")
                self.accepted = True
            elif isinstance(frame, dict):
                update = frame.get("WindowOpenedOrChanged")
                window = update.get("window") if isinstance(update, dict) else None
                wake |= "WindowsChanged" in frame or (
                    isinstance(window, dict) and window.get("app_id") == app_id
                )
        return wake

    def wait(self, seconds, app_id):
        """Events never renew the wait; socket reads and frame sizes are bounded."""
        until = time.monotonic() + seconds
        remaining = MAX_BYTES_PER_WAIT
        while self.stream is not None and (left := until - time.monotonic()) > 0:
            try:
                self.stream.settimeout(left)
                data = self.stream.recv(65536)
                remaining -= len(data)
                if not data or remaining < 0:
                    self.disable()
                elif self._chunk(data, app_id):
                    self.wakes += 1
                    return
            except TimeoutError:
                break
            except (OSError, ValueError, RecursionError):
                self.disable()
        # No reconnect and no retry of a launch. A broken hint costs at most the normal poll wait.
        time.sleep(max(0.0, until - time.monotonic()))


@contextmanager
def window_wake(path):
    wake = WindowWake(None)
    try:
        try:
            wake.stream = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            wake.stream.settimeout(0.4)
            wake.stream.connect(path)
            wake.stream.sendall(b'"EventStream"\n')
        except OSError:
            wake.disable()
        yield wake
    finally:
        wake.disable()
