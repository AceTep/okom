"""Send gaze messages over UDP: to app/ and a copy to gaze.monitor (the gaze dot)."""

from __future__ import annotations

import logging
import socket
from collections.abc import Sequence

from shared.protocol import GazeMessage

log = logging.getLogger(__name__)


class GazeSender:
    def __init__(self, host: str, ports: Sequence[int]) -> None:
        self._targets = [(host, port) for port in ports]
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sent = 0
        self.failed = 0

    def send(self, msg: GazeMessage) -> None:
        data = msg.to_json().encode()
        for target in self._targets:
            try:
                self._sock.sendto(data, target)
            except OSError as exc:  # e.g. network unreachable; never stop the engine for it
                self.failed += 1
                if self.failed == 1:
                    log.warning("cannot send to udp://%s:%d: %s", *target, exc)
        self.sent += 1

    def close(self) -> None:
        self._sock.close()
