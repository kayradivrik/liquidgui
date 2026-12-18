"""Desktop notification + optional audible alarm helper (GUI and root systemd daemon)."""

from __future__ import annotations

import os
import pwd
import shutil
import subprocess
import time
from pathlib import Path
from typing import Dict, Optional

SYSTEM_ALARM_SOUNDS = (
    "/usr/share/sounds/freedesktop/stereo/alarm-clock-elapsed.oga",
    "/usr/share/sounds/freedesktop/stereo/dialog-warning.oga",
    "/usr/share/sounds/freedesktop/stereo/bell.oga",
)


class NotificationManager:
    """Rate-limited desktop notification & emergency audio alert dispatcher."""

    def __init__(self, cooldown_sec: float = 60.0) -> None:
        self.cooldown_sec = cooldown_sec
        self._last_sent: Dict[str, float] = {}

    def send_info(
        self,
        key: str,
        title: str,
        body: str,
        dnd_active: bool = False,
        force: bool = False,
    ) -> bool:
        """Send a normal-urgency notification; suppressed when Smart DND is active during games."""
        if dnd_active and not force:
            return False
        return self._dispatch(key, "normal", title, body, play_sound=False, force=force)

    def send_critical(
        self,
        key: str,
        title: str,
        body: str,
        sound_enabled: bool = False,
        force: bool = False,
    ) -> bool:
        """ALWAYS send critical emergency alerts (bypasses Smart DND) with optional audio alarm."""
        return self._dispatch(key, "critical", title, body, play_sound=sound_enabled, force=force)

    def send_test(self, sound_enabled: bool = False) -> bool:
        """Send an immediate test alert so the user can verify notifications & sound."""
        return self.send_critical(
            key="test_alert",
            title="NZXT Control — Bildirim Testi",
            body="Kritik uyarı sistemi ve oyun içi bildirimler sorunsuz çalışıyor!",
            sound_enabled=sound_enabled,
            force=True,
        )

    def _dispatch(
        self,
        key: str,
        urgency: str,
        title: str,
        body: str,
        play_sound: bool,
        force: bool,
    ) -> bool:
        now = time.monotonic()
        last = self._last_sent.get(key)
        if not force and last is not None and (now - last) < self.cooldown_sec:
            return False

        notify_bin = shutil.which("notify-send")
        sent = False
        if notify_bin:
            if os.geteuid() == 0:
                sent = self._broadcast_to_user_sessions(notify_bin, urgency, title, body)
            else:
                sent = self._run_cmd(
                    [notify_bin, "-u", urgency, "-a", "NZXT Control", title, body]
                )

        if play_sound:
            self._play_alarm_sound()

        if sent or play_sound:
            self._last_sent[key] = now
        return sent

    def _play_alarm_sound(self) -> bool:
        """Non-blocking emergency beep via PipeWire/PulseAudio/libcanberra (never blocks daemon loop)."""
        if os.geteuid() == 0:
            return False

        def _spawn(cmd: list[str]) -> bool:
            try:
                subprocess.Popen(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                return True
            except OSError:
                return False

        canberra = shutil.which("canberra-gtk-play")
        if canberra and _spawn([canberra, "-i", "dialog-warning"]):
            return True

        sound_file = next((p for p in SYSTEM_ALARM_SOUNDS if Path(p).exists()), None)
        if not sound_file:
            return False

        for player in ("pw-play", "paplay"):
            bin_path = shutil.which(player)
            if bin_path and _spawn([bin_path, sound_file]):
                return True
        return False

    def _broadcast_to_user_sessions(
        self, notify_bin: str, urgency: str, title: str, body: str
    ) -> bool:
        """Deliver notifications to active desktop user sessions from a root systemd service."""
        run_user = Path("/run/user")
        if not run_user.exists():
            return False

        delivered = False
        for uid_dir in sorted(run_user.iterdir()):
            if not uid_dir.name.isdigit():
                continue
            uid = int(uid_dir.name)
            if uid < 1000:
                continue
            bus_sock = uid_dir / "bus"
            if not bus_sock.exists():
                continue

            try:
                user_info = pwd.getpwuid(uid)
            except KeyError:
                continue

            env = {
                "DBUS_SESSION_BUS_ADDRESS": f"unix:path={bus_sock}",
                "XDG_RUNTIME_DIR": str(uid_dir),
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            }
            runuser_bin = shutil.which("runuser")
            if runuser_bin:
                cmd = [
                    runuser_bin,
                    "-u",
                    user_info.pw_name,
                    "--",
                    notify_bin,
                    "-u",
                    urgency,
                    "-a",
                    "NZXT Control",
                    title,
                    body,
                ]
                if self._run_cmd(cmd, env=env):
                    delivered = True
        return delivered

    @staticmethod
    def _run_cmd(cmd: list[str], env: Optional[dict[str, str]] = None) -> bool:
        try:
            proc = subprocess.run(
                cmd,
                env=env,
                capture_output=True,
                timeout=3.0,
                check=False,
            )
            return proc.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False
