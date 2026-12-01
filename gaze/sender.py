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
        self.sent = 0  # messages that reached at least one target
        self.failed = dict.fromkeys(ports, 0)  # failed sends per port

    def send(self, msg: GazeMessage) -> None:
        data = msg.to_json().encode()
        delivered = False
        for host, port in self._targets:
            try:
                self._sock.sendto(data, (host, port))
                delivered = True
            except OSError as exc:  # e.g. network unreachable; never stop the engine for it
                self.failed[port] += 1
                if self.failed[port] == 1:  # first failure of each target, not only the first
                    log.warning("cannot send to udp://%s:%d: %s", host, port, exc)
        if delivered:
            self.sent += 1

    def close(self) -> None:
        self._sock.close()
