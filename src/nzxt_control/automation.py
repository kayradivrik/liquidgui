"""Automation engines: GameMode detector, Night quiet/dim schedule, and Turbo %100 timer."""

from __future__ import annotations

import datetime
import time
from pathlib import Path
from typing import Iterable, Optional, Sequence, Set, Tuple

try:
    import psutil  # type: ignore
except ImportError:  # pragma: no cover
    psutil = None  # type: ignore

# Common Linux gaming runtimes & wrappers (case-insensitive matching)
DEFAULT_GAME_PROCESSES: Tuple[str, ...] = (
    "gamescope",
    "reaper",           # Steam game launch supervisor
    "wine64-preloader",
    "wineserver",
    "lutris-wrapper",
    "cs2",
    "dota2",
    "cyberpunk2077.exe",
    "eldenring.exe",
    "valorant",
    "gta5.exe",
    "rdr2.exe",
    "witcher3.exe",
    "helldivers2.exe",
    "bg3_dx11.exe",
    "bg3.exe",
    "apex",
    "overwatch.exe",
)


def list_running_process_names(proc_root: Path = Path("/proc")) -> Set[str]:
    """Read active process names cheaply via psutil or Linux `/proc/*/comm`."""
    names: Set[str] = set()
    if psutil is not None:
        try:
            for proc in psutil.process_iter(attrs=["name"]):
                n = (proc.info.get("name") or "").strip().lower()
                if n:
                    names.add(n)
            return names
        except Exception:
            pass

    if proc_root.exists():
        try:
            for entry in proc_root.iterdir():
                if not entry.name.isdigit():
                    continue
                comm = entry / "comm"
                try:
                    name = comm.read_text(encoding="utf-8", errors="ignore").strip().lower()
                    if name:
                        names.add(name)
                except OSError:
                    continue
        except OSError:
            pass
    return names


class GameDetector:
    """Detects active games with exit cooldown to avoid flapping profiles."""

    def __init__(self, exit_cooldown_sec: float = 30.0) -> None:
        self.exit_cooldown_sec = exit_cooldown_sec
        self.active: bool = False
        self.active_game: str = ""
        self._last_seen_time: float = 0.0

    def evaluate(
        self,
        enabled: bool,
        watched_processes: Sequence[str],
        running_processes: Optional[Iterable[str]] = None,
        now: Optional[float] = None,
    ) -> Tuple[bool, str]:
        if not enabled:
            self.active = False
            self.active_game = ""
            return False, ""

        ts = time.monotonic() if now is None else now
        running = (
            {p.strip().lower() for p in running_processes if p}
            if running_processes is not None
            else list_running_process_names()
        )
        targets = [w.strip().lower() for w in watched_processes if w and w.strip()]

        matched = ""
        for target in targets:
            if target in running:
                matched = target
                break

        if matched:
            self.active = True
            self.active_game = matched
            self._last_seen_time = ts
            return True, matched

        if self.active and (ts - self._last_seen_time) < self.exit_cooldown_sec:
            return True, self.active_game

        self.active = False
        self.active_game = ""
        return False, ""


class AppSyncMatcher:
    """Matches per-application cooling + RGB rules with exit cooldown to avoid flapping."""

    def __init__(self, exit_cooldown_sec: float = 20.0) -> None:
        self.exit_cooldown_sec = exit_cooldown_sec
        self.active_rule: Optional[object] = None
        self._last_seen_time: float = 0.0

    def evaluate(
        self,
        rules: Sequence[object],
        running_processes: Optional[Iterable[str]] = None,
        now: Optional[float] = None,
    ) -> Optional[object]:
        if not rules:
            self.active_rule = None
            return None

        ts = time.monotonic() if now is None else now
        running = (
            {p.strip().lower() for p in running_processes if p}
            if running_processes is not None
            else list_running_process_names()
        )

        for rule in rules:
            if not getattr(rule, "enabled", True):
                continue
            proc = str(getattr(rule, "process_name", "")).strip().lower()
            if proc and proc in running:
                self.active_rule = rule
                self._last_seen_time = ts
                return rule

        if self.active_rule is not None and (ts - self._last_seen_time) < self.exit_cooldown_sec:
            return self.active_rule

        self.active_rule = None
        return None


def is_in_night_window(
    start_hour: int,
    end_hour: int,
    now_dt: Optional[datetime.datetime] = None,
) -> bool:
    """Return True if current local hour falls within [start_hour, end_hour) (handles midnight wrap)."""
    current = now_dt or datetime.datetime.now()
    h = current.hour
    s = start_hour % 24
    e = end_hour % 24
    if s == e:
        return False
    if s < e:
        return s <= h < e
    # Wraps across midnight, e.g., 23:00 -> 08:00
    return h >= s or h < e


class TurboTimer:
    """Temporary %100 Turbo flush countdown override."""

    def __init__(self) -> None:
        self._expires_at: float = 0.0

    MAX_TURBO_DURATION_SEC: float = 1800.0  # 30-minute cap to avoid unnecessary 100% wear

    def activate(self, duration_sec: float = 300.0, now: Optional[float] = None) -> None:
        ts = time.monotonic() if now is None else now
        clamped = max(10.0, min(self.MAX_TURBO_DURATION_SEC, float(duration_sec)))
        self._expires_at = ts + clamped

    def cancel(self) -> None:
        self._expires_at = 0.0

    def remaining_sec(self, now: Optional[float] = None) -> int:
        if self._expires_at <= 0.0:
            return 0
        ts = time.monotonic() if now is None else now
        rem = self._expires_at - ts
        if rem <= 0.0:
            self._expires_at = 0.0
            return 0
        return int(round(rem))

    def is_active(self, now: Optional[float] = None) -> bool:
        return self.remaining_sec(now=now) > 0
