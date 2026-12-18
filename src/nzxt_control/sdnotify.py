"""Zero-dependency systemd sd_notify & Watchdog client."""

from __future__ import annotations

import os
import socket
from typing import Optional


class SystemdNotifier:
    """Sends READY=1, WATCHDOG=1, STATUS=..., STOPPING=1 over $NOTIFY_SOCKET."""

    def __init__(self, socket_path: Optional[str] = None) -> None:
        self._address = socket_path if socket_path is not None else os.environ.get("NOTIFY_SOCKET")

    @property
    def enabled(self) -> bool:
        return bool(self._address)

    def notify(self, payload: str) -> bool:
        """Send a raw sd_notify datagram. Returns True on success, False if unavailable."""
        if not self._address:
            return False

        addr = self._address
        if addr.startswith("@"):
            # Abstract namespace Unix socket
            addr = "\0" + addr[1:]

        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
                sock.settimeout(1.0)
                sock.sendto(payload.encode("utf-8"), addr)
            return True
        except OSError:
            return False

    def ready(self, status: str = "") -> bool:
        msg = "READY=1"
        if status:
            msg += f"\nSTATUS={status}"
        return self.notify(msg)

    def watchdog(self, status: str = "") -> bool:
        msg = "WATCHDOG=1"
        if status:
            msg += f"\nSTATUS={status}"
        return self.notify(msg)

    def reloading(self, status: str = "") -> bool:
        msg = "RELOADING=1"
        if status:
            msg += f"\nSTATUS={status}"
        return self.notify(msg)

    def stopping(self, status: str = "") -> bool:
        msg = "STOPPING=1"
        if status:
            msg += f"\nSTATUS={status}"
        return self.notify(msg)
