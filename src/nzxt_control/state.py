"""Single-writer runtime IPC state shared between systemd daemon and GUI.

The daemon writes telemetry atomically to `/run/nzxt-control/state.json`.
When the daemon is active, the GUI reads live telemetry from this file with
ZERO extra USB HID traffic and reloads the daemon via config update + SIGHUP.
"""

from __future__ import annotations

import json
import os
import signal
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from .liquidctl_client import (
    FanChannelReading,
    HardwareSnapshot,
    KrakenStatus,
    SmartDeviceStatus,
)
from .sensors import SystemTemps

SYSTEM_RUNTIME_DIR = Path("/run/nzxt-control")
STATE_FILENAME = "state.json"
LOCK_FILENAME = "liquidctl.lock"
COMMAND_FILENAME = "command.json"


def resolve_runtime_dir(explicit_dir: str | Path | None = None) -> Path:
    """Resolve runtime directory, preferring systemd's `/run/nzxt-control`."""
    if explicit_dir:
        return Path(explicit_dir)

    env_dir = os.environ.get("NZXT_CONTROL_RUNTIME_DIR")
    if env_dir:
        return Path(env_dir)

    if SYSTEM_RUNTIME_DIR.exists():
        return SYSTEM_RUNTIME_DIR

    xdg_runtime = os.environ.get("XDG_RUNTIME_DIR")
    if xdg_runtime:
        return Path(xdg_runtime) / "nzxt-control"

    return Path.home() / ".cache" / "nzxt-control"


def resolve_state_path(runtime_dir: str | Path | None = None) -> Path:
    return resolve_runtime_dir(runtime_dir) / STATE_FILENAME


def resolve_command_path(runtime_dir: str | Path | None = None) -> Path:
    return resolve_runtime_dir(runtime_dir) / COMMAND_FILENAME


def resolve_lock_path(runtime_dir: str | Path | None = None) -> Path:
    """Resolve HID flock path outside sticky `/tmp` to avoid fs.protected_regular errors."""
    rdir = resolve_runtime_dir(runtime_dir)
    if rdir == SYSTEM_RUNTIME_DIR and not os.access(rdir, os.W_OK):
        # Fallback to user-owned runtime dir if system dir exists but isn't writable by user.
        xdg_runtime = os.environ.get("XDG_RUNTIME_DIR")
        if xdg_runtime:
            return Path(xdg_runtime) / "nzxt-control" / LOCK_FILENAME
        return Path.home() / ".cache" / "nzxt-control" / LOCK_FILENAME
    return rdir / LOCK_FILENAME


def _num_int(val: Any, default: int = 0) -> int:
    if val is None or isinstance(val, bool):
        return default
    try:
        return int(round(float(val)))
    except (ValueError, TypeError):
        return default


def _num_float(val: Any, default: float = 0.0) -> float:
    if val is None or isinstance(val, bool):
        return default
    try:
        out = float(val)
        return default if out != out else out
    except (ValueError, TypeError):
        return default


@dataclass
class DaemonState:
    """Serialized live state produced by CoolingDaemon and consumed by the GUI & Waybar CLI."""

    daemon_pid: int
    updated_at: float
    poll_interval_sec: float
    config_path: str
    active_profile: str
    daemon_started_at: float = 0.0
    emergency_active: bool = False
    emergency_reason: str = ""
    pump_stall_detected: bool = False
    blind_flight_active: bool = False
    consecutive_errors: int = 0
    target_pump_duty: Optional[int] = None
    target_fan_duty: Optional[int] = None
    game_mode_active: bool = False
    active_game_name: str = ""
    night_mode_active: bool = False
    turbo_remaining_sec: int = 0
    health_score: int = 100
    health_status_label: str = "Mükemmel"
    health_issues: List[str] = field(default_factory=list)
    fan_stall_channels: List[str] = field(default_factory=list)
    liquid_rate_c_per_min: float = 0.0
    recent_events: List[Dict[str, Any]] = field(default_factory=list)
    kernel_driver_warnings: List[str] = field(default_factory=list)
    snapshot: HardwareSnapshot = field(default_factory=HardwareSnapshot)
    system_temps: SystemTemps = field(default_factory=SystemTemps)

    def is_fresh(self, now: Optional[float] = None, max_age_sec: Optional[float] = None) -> bool:
        current = time.time() if now is None else now
        limit = max_age_sec if max_age_sec is not None else max(10.0, self.poll_interval_sec * 4.0)
        return (current - self.updated_at) <= limit

    def to_dict(self) -> Dict[str, Any]:
        snap = self.snapshot
        kraken_dict = None
        if snap.kraken is not None:
            kraken_dict = {
                "description": snap.kraken.description,
                "address": snap.kraken.address,
                "liquid_temp_c": snap.kraken.liquid_temp_c,
                "pump_rpm": snap.kraken.pump_rpm,
                "pump_duty_pct": snap.kraken.pump_duty_pct,
                "fan_rpm": snap.kraken.fan_rpm,
                "fan_duty_pct": snap.kraken.fan_duty_pct,
                "has_direct_fan": snap.kraken.has_direct_fan,
            }

        smart_dict = None
        if snap.smart_device is not None:
            smart_dict = {
                "description": snap.smart_device.description,
                "address": snap.smart_device.address,
                "noise_db": snap.smart_device.noise_db,
                "fans": [
                    {
                        "name": f.name,
                        "rpm": f.rpm,
                        "duty_pct": f.duty_pct,
                        "control_mode": f.control_mode,
                    }
                    for f in snap.smart_device.fans
                ],
            }

        return {
            "daemon_pid": self.daemon_pid,
            "daemon_started_at": self.daemon_started_at,
            "updated_at": self.updated_at,
            "poll_interval_sec": self.poll_interval_sec,
            "config_path": self.config_path,
            "active_profile": self.active_profile,
            "emergency_active": self.emergency_active,
            "emergency_reason": self.emergency_reason,
            "pump_stall_detected": self.pump_stall_detected,
            "blind_flight_active": self.blind_flight_active,
            "consecutive_errors": self.consecutive_errors,
            "target_pump_duty": self.target_pump_duty,
            "target_fan_duty": self.target_fan_duty,
            "game_mode_active": self.game_mode_active,
            "active_game_name": self.active_game_name,
            "night_mode_active": self.night_mode_active,
            "turbo_remaining_sec": self.turbo_remaining_sec,
            "health_score": self.health_score,
            "health_status_label": self.health_status_label,
            "health_issues": list(self.health_issues),
            "fan_stall_channels": list(self.fan_stall_channels),
            "liquid_rate_c_per_min": self.liquid_rate_c_per_min,
            "recent_events": list(self.recent_events),
            "kernel_driver_warnings": list(self.kernel_driver_warnings),
            "snapshot": {
                "kraken": kraken_dict,
                "smart_device": smart_dict,
                "warnings": list(snap.warnings),
                "error": snap.error,
                "timestamp": snap.timestamp,
            },
            "system_temps": {
                "cpu_temp_c": self.system_temps.cpu_temp_c,
                "cpu_source": self.system_temps.cpu_source,
                "gpu_temp_c": self.system_temps.gpu_temp_c,
                "gpu_name": self.system_temps.gpu_name,
                "gpu_error": self.system_temps.gpu_error,
                "cpu_usage_pct": self.system_temps.cpu_usage_pct,
                "cpu_freq_mhz": self.system_temps.cpu_freq_mhz,
                "gpu_usage_pct": self.system_temps.gpu_usage_pct,
                "gpu_freq_mhz": self.system_temps.gpu_freq_mhz,
                "gpu_power_w": self.system_temps.gpu_power_w,
                "gpu_vram_used_mb": self.system_temps.gpu_vram_used_mb,
                "gpu_vram_total_mb": self.system_temps.gpu_vram_total_mb,
                "ram_used_gb": self.system_temps.ram_used_gb,
                "ram_total_gb": self.system_temps.ram_total_gb,
                "ram_pct": self.system_temps.ram_pct,
                "disk_used_gb": self.system_temps.disk_used_gb,
                "disk_total_gb": self.system_temps.disk_total_gb,
                "disk_pct": self.system_temps.disk_pct,
                "net_rx_mbps": self.system_temps.net_rx_mbps,
                "net_tx_mbps": self.system_temps.net_tx_mbps,
            },
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "DaemonState":
        snap_raw = data.get("snapshot") or {}
        kraken = None
        if isinstance(snap_raw.get("kraken"), dict):
            k = snap_raw["kraken"]
            kraken = KrakenStatus(
                description=str(k.get("description", "")),
                address=str(k.get("address", "")),
                liquid_temp_c=k.get("liquid_temp_c"),
                pump_rpm=k.get("pump_rpm"),
                pump_duty_pct=k.get("pump_duty_pct"),
                fan_rpm=k.get("fan_rpm"),
                fan_duty_pct=k.get("fan_duty_pct"),
                has_direct_fan=bool(k.get("has_direct_fan", False)),
            )

        smart = None
        if isinstance(snap_raw.get("smart_device"), dict):
            s = snap_raw["smart_device"]
            fans = [
                FanChannelReading(
                    name=str(f.get("name", "")),
                    rpm=f.get("rpm"),
                    duty_pct=f.get("duty_pct"),
                    control_mode=str(f.get("control_mode", "")),
                )
                for f in (s.get("fans") or [])
                if isinstance(f, dict)
            ]
            smart = SmartDeviceStatus(
                description=str(s.get("description", "")),
                address=str(s.get("address", "")),
                fans=fans,
                noise_db=s.get("noise_db"),
            )

        snapshot = HardwareSnapshot(
            kraken=kraken,
            smart_device=smart,
            warnings=[str(w) for w in (snap_raw.get("warnings") or [])],
            error=snap_raw.get("error"),
            timestamp=_num_float(snap_raw.get("timestamp", data.get("updated_at")), 0.0),
        )

        st_raw = data.get("system_temps") if isinstance(data.get("system_temps"), dict) else {}
        sys_temps = SystemTemps(
            cpu_temp_c=st_raw.get("cpu_temp_c"),
            cpu_source=str(st_raw.get("cpu_source") or ""),
            gpu_temp_c=st_raw.get("gpu_temp_c"),
            gpu_name=str(st_raw.get("gpu_name") or ""),
            gpu_error=st_raw.get("gpu_error"),
            cpu_usage_pct=st_raw.get("cpu_usage_pct"),
            cpu_freq_mhz=st_raw.get("cpu_freq_mhz"),
            gpu_usage_pct=st_raw.get("gpu_usage_pct"),
            gpu_freq_mhz=st_raw.get("gpu_freq_mhz"),
            gpu_power_w=st_raw.get("gpu_power_w"),
            gpu_vram_used_mb=st_raw.get("gpu_vram_used_mb"),
            gpu_vram_total_mb=st_raw.get("gpu_vram_total_mb"),
            ram_used_gb=st_raw.get("ram_used_gb"),
            ram_total_gb=st_raw.get("ram_total_gb"),
            ram_pct=st_raw.get("ram_pct"),
            disk_used_gb=st_raw.get("disk_used_gb"),
            disk_total_gb=st_raw.get("disk_total_gb"),
            disk_pct=st_raw.get("disk_pct"),
            net_rx_mbps=st_raw.get("net_rx_mbps"),
            net_tx_mbps=st_raw.get("net_tx_mbps"),
        )

        return cls(
            daemon_pid=_num_int(data.get("daemon_pid"), 0),
            daemon_started_at=_num_float(data.get("daemon_started_at"), 0.0),
            updated_at=_num_float(data.get("updated_at"), 0.0),
            poll_interval_sec=_num_float(data.get("poll_interval_sec"), 2.0),
            config_path=str(data.get("config_path") or ""),
            active_profile=str(data.get("active_profile") or "balanced"),
            emergency_active=bool(data.get("emergency_active", False)),
            emergency_reason=str(data.get("emergency_reason") or ""),
            pump_stall_detected=bool(data.get("pump_stall_detected", False)),
            blind_flight_active=bool(data.get("blind_flight_active", False)),
            consecutive_errors=_num_int(data.get("consecutive_errors"), 0),
            target_pump_duty=data.get("target_pump_duty"),
            target_fan_duty=data.get("target_fan_duty"),
            game_mode_active=bool(data.get("game_mode_active", False)),
            active_game_name=str(data.get("active_game_name") or ""),
            night_mode_active=bool(data.get("night_mode_active", False)),
            turbo_remaining_sec=_num_int(data.get("turbo_remaining_sec"), 0),
            health_score=_num_int(data.get("health_score"), 100),
            health_status_label=str(data.get("health_status_label") or "Mükemmel"),
            health_issues=[str(i) for i in (data.get("health_issues") or [])],
            fan_stall_channels=[str(c) for c in (data.get("fan_stall_channels") or [])],
            liquid_rate_c_per_min=_num_float(data.get("liquid_rate_c_per_min"), 0.0),
            recent_events=[e for e in (data.get("recent_events") or []) if isinstance(e, dict)],
            kernel_driver_warnings=[str(w) for w in (data.get("kernel_driver_warnings") or [])],
            snapshot=snapshot,
            system_temps=sys_temps,
        )


def write_daemon_state(state: DaemonState, state_path: Optional[Path] = None) -> Optional[Path]:
    """Atomically write daemon live state JSON readable by wheel/users."""
    target = state_path or resolve_state_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = target.with_suffix(".tmp")
        payload = json.dumps(state.to_dict(), ensure_ascii=False)
        tmp_path.write_text(payload, encoding="utf-8")
        try:
            os.chmod(tmp_path, 0o664)
        except OSError:
            pass
        tmp_path.replace(target)
        return target
    except OSError:
        return None


def read_fresh_daemon_state(
    state_path: Optional[Path] = None,
    max_age_sec: Optional[float] = None,
) -> Optional[DaemonState]:
    """Read daemon state if present and recently updated; returns None if daemon is inactive."""
    target = state_path or resolve_state_path()
    if not target.exists():
        return None

    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return None
        state = DaemonState.from_dict(raw)
    except (OSError, ValueError, TypeError):
        return None

    if not state.is_fresh(max_age_sec=max_age_sec):
        return None

    return state


def signal_daemon_reload(daemon_pid: int) -> bool:
    """Send SIGHUP to the daemon PID if permitted (best-effort instant config reload)."""
    if daemon_pid <= 0:
        return False
    try:
        os.kill(daemon_pid, signal.SIGHUP)
        return True
    except OSError:
        # Unprivileged GUI signalling a root daemon gets EPERM; daemon still reloads via mtime!
        return False


def send_daemon_command(
    action: str,
    payload: Optional[Dict[str, Any]] = None,
    command_path: Optional[Path] = None,
) -> bool:
    """Write an atomic one-shot control command (`turbo`, `cancel_turbo`, `reinit_usb`) for the daemon.

    Works cleanly from an unprivileged `wheel` GUI/CLI talking to a root `systemd` daemon!
    """
    target = command_path or resolve_command_path()
    data = {"action": action, "timestamp": time.time(), "payload": payload or {}}
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        try:
            os.chmod(tmp, 0o664)
        except OSError:
            pass
        tmp.replace(target)
        return True
    except OSError:
        return False


def consume_daemon_command(command_path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """Read and remove a pending control command if present."""
    target = command_path or resolve_command_path()
    if not target.exists():
        return None
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        target.unlink(missing_ok=True)
        return raw if isinstance(raw, dict) else None
    except (OSError, ValueError):
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass
        return None
