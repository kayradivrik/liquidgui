"""Configuration management, per-channel fan/pump control, RGB lighting, and cooling profiles."""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List

from .automation import DEFAULT_GAME_PROCESSES
from .rgb import RGB_PRESETS, RgbLightingConfig
from .safety import (
    CurvePoint,
    EMERGENCY_LIQUID_TEMP_C,
    MIN_FAN_DUTY,
    MIN_PUMP_DUTY,
    clamp_fan_duty,
    clamp_pump_duty,
    interpolate_curve,
    sanitize_curve,
)

SYSTEM_CONFIG_PATH = Path("/etc/nzxt-control/config.json")
USER_CONFIG_PATH = Path.home() / ".config" / "nzxt-control" / "config.json"

PROFILE_LABELS: Dict[str, str] = {
    "silent": "Sessiz",
    "balanced": "Dengeli",
    "performance": "Performans",
    "custom": "Özel",
}

BUILTIN_PROFILES: Dict[str, Dict[str, List[CurvePoint]]] = {
    "silent": {
        "pump_curve": [(25, 45), (30, 50), (35, 65), (38, 85), (40, 100)],
        "fan_curve": [(25, 30), (30, 35), (35, 55), (38, 80), (40, 100)],
    },
    "balanced": {
        "pump_curve": [(25, 50), (30, 60), (35, 75), (38, 90), (40, 100)],
        "fan_curve": [(25, 35), (30, 45), (35, 65), (38, 85), (40, 100)],
    },
    "performance": {
        "pump_curve": [(25, 70), (30, 80), (35, 90), (38, 100), (40, 100)],
        "fan_curve": [(25, 50), (30, 65), (35, 85), (38, 100), (40, 100)],
    },
}

SMART_FAN_CHANNELS = ("fan1", "fan2", "fan3")

DEFAULT_FAN_LABELS = {
    "fan1": "Fan 1 (Radyatör / Ön)",
    "fan2": "Fan 2 (Üst / Egzoz)",
    "fan3": "Fan 3 (Arka / Kasa)",
}


# Built-in safe reference curves when a fan channel tracks CPU or GPU temp directly
AUX_THERMAL_CURVE: List[CurvePoint] = [(40, 35), (55, 50), (70, 75), (80, 95), (85, 100)]

VALID_FAN_TEMP_SOURCES = ("liquid", "gpu", "cpu")


def _safe_int(value: Any, default: int) -> int:
    if value is None or isinstance(value, bool):
        return default
    try:
        return int(round(float(value)))
    except (ValueError, TypeError):
        return default


def _safe_float(value: Any, default: float) -> float:
    if value is None or isinstance(value, bool):
        return default
    try:
        val = float(value)
        return default if (val != val) else val  # reject NaN
    except (ValueError, TypeError):
        return default


@dataclass
class FanChannelConfig:
    """Per-channel fan control settings for NZXT Smart Device V2 (fan1, fan2, fan3)."""

    label: str = "Fan"
    mode: str = "curve"  # "curve" (tracks selected sensor + offset) or "fixed"
    temp_source: str = "liquid"  # "liquid", "gpu", or "cpu"
    fixed_duty: int = 50
    offset_pct: int = 0
    min_duty: int = MIN_FAN_DUTY  # Calibrated safe minimum start/spin duty (30..60%)

    def sanitized(self, default_label: str = "Fan") -> "FanChannelConfig":
        mode = self.mode if self.mode in ("curve", "fixed") else "curve"
        src = self.temp_source if self.temp_source in VALID_FAN_TEMP_SOURCES else "liquid"
        safe_min = max(MIN_FAN_DUTY, min(60, int(round(self.min_duty))))
        return FanChannelConfig(
            label=(self.label or default_label).strip()[:40] or default_label,
            mode=mode,
            temp_source=src,
            fixed_duty=max(safe_min, clamp_fan_duty(self.fixed_duty)),
            offset_pct=max(-15, min(30, int(round(self.offset_pct)))),
            min_duty=safe_min,
        )

    def compute_duty(
        self,
        curve_duty: int,
        gpu_temp_c: float | None = None,
        cpu_temp_c: float | None = None,
        liquid_temp_c: float | None = None,
    ) -> int:
        """Compute safe duty for this channel (strictly >= max(MIN_FAN_DUTY, min_duty), never 0%).

        Thermal safety floor: when liquid temperature rises >= 37°C (or curve_duty >= 80%),
        even fixed-mode or GPU/CPU-tracked channels automatically track upward so radiator/case
        fans cannot starve the loop and cause 35% <-> 100% emergency sawtooth cycling.
        """
        floor = max(MIN_FAN_DUTY, min(60, int(self.min_duty)))
        thermal_floor = floor
        if liquid_temp_c is not None and liquid_temp_c >= 38.0:
            thermal_floor = max(thermal_floor, clamp_fan_duty(curve_duty))
        elif (liquid_temp_c is not None and liquid_temp_c >= 37.0) or curve_duty >= 80:
            thermal_floor = max(thermal_floor, clamp_fan_duty(curve_duty - 10))

        if self.mode == "fixed":
            return max(thermal_floor, clamp_fan_duty(self.fixed_duty))

        base = curve_duty
        if self.temp_source == "gpu" and gpu_temp_c is not None:
            base = _interpolate_aux_temp(gpu_temp_c)
        elif self.temp_source == "cpu" and cpu_temp_c is not None:
            base = _interpolate_aux_temp(cpu_temp_c)

        # Dampen negative offsets at elevated liquid temperatures so cooling is never starved
        eff_offset = max(0, self.offset_pct) if (liquid_temp_c is not None and liquid_temp_c >= 37.0) else self.offset_pct
        return max(thermal_floor, clamp_fan_duty(base + eff_offset))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "label": self.label,
            "mode": self.mode,
            "temp_source": self.temp_source,
            "fixed_duty": self.fixed_duty,
            "offset_pct": self.offset_pct,
            "min_duty": self.min_duty,
        }

    @classmethod
    def from_dict(cls, data: Any, default_label: str = "Fan") -> "FanChannelConfig":
        if not isinstance(data, dict):
            return cls(label=default_label).sanitized(default_label)
        return cls(
            label=str(data.get("label") or default_label),
            mode=str(data.get("mode") or "curve"),
            temp_source=str(data.get("temp_source") or "liquid"),
            fixed_duty=_safe_int(data.get("fixed_duty"), 50),
            offset_pct=_safe_int(data.get("offset_pct"), 0),
            min_duty=_safe_int(data.get("min_duty"), MIN_FAN_DUTY),
        ).sanitized(default_label)


def _interpolate_aux_temp(temp_c: float) -> int:
    """Linearly interpolate a CPU/GPU temperature onto AUX_THERMAL_CURVE (clamped >= 30%)."""
    if temp_c <= AUX_THERMAL_CURVE[0][0]:
        return clamp_fan_duty(AUX_THERMAL_CURVE[0][1])
    if temp_c >= AUX_THERMAL_CURVE[-1][0]:
        return clamp_fan_duty(AUX_THERMAL_CURVE[-1][1])
    for i in range(len(AUX_THERMAL_CURVE) - 1):
        t0, d0 = AUX_THERMAL_CURVE[i]
        t1, d1 = AUX_THERMAL_CURVE[i + 1]
        if t0 <= temp_c <= t1:
            ratio = (temp_c - t0) / (t1 - t0)
            return clamp_fan_duty(d0 + ratio * (d1 - d0))
    return clamp_fan_duty(AUX_THERMAL_CURVE[-1][1])


def _default_fan_channels() -> Dict[str, FanChannelConfig]:
    return {
        ch: FanChannelConfig(label=DEFAULT_FAN_LABELS[ch], mode="curve", fixed_duty=50, offset_pct=0)
        for ch in SMART_FAN_CHANNELS
    }


@dataclass
class AppSyncRule:
    """Per-application cooling profile + RGB theme rule (NZXT CAM App Sync equivalent)."""

    process_name: str
    cooling_profile: str = "performance"
    rgb_preset: str = ""  # Empty = keep current RGB; or key from RGB_PRESETS
    enabled: bool = True

    def sanitized(self) -> "AppSyncRule":
        proc = (self.process_name or "").strip().lower()[:64]
        rgb_key = self.rgb_preset if self.rgb_preset in RGB_PRESETS else ""
        return AppSyncRule(
            process_name=proc,
            cooling_profile=(self.cooling_profile or "performance").strip()[:40],
            rgb_preset=rgb_key,
            enabled=bool(self.enabled),
        )

    def to_dict(self) -> Dict[str, Any]:
        c = self.sanitized()
        return {
            "process_name": c.process_name,
            "cooling_profile": c.cooling_profile,
            "rgb_preset": c.rgb_preset,
            "enabled": c.enabled,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "AppSyncRule":
        if not isinstance(data, dict):
            return cls(process_name="").sanitized()
        return cls(
            process_name=str(data.get("process_name", "")),
            cooling_profile=str(data.get("cooling_profile", "performance")),
            rgb_preset=str(data.get("rgb_preset", "")),
            enabled=bool(data.get("enabled", True)),
        ).sanitized()


@dataclass
class AutomationConfig:
    """GameMode, App Sync rules, Night schedule, Smart DND, audible alarm, and secondary thresholds."""

    game_mode_enabled: bool = True
    game_profile: str = "performance"
    game_processes: List[str] = field(default_factory=lambda: list(DEFAULT_GAME_PROCESSES))
    app_sync_rules: List[AppSyncRule] = field(default_factory=list)
    night_mode_enabled: bool = False
    night_start_hour: int = 23
    night_end_hour: int = 8
    night_dim_rgb_pct: int = 25
    night_turn_off_rgb: bool = False
    night_use_silent_profile: bool = True
    smart_dnd: bool = True
    sound_alerts: bool = True
    prewarn_temp_c: float = 37.5
    gpu_boost_temp_c: float = 83.0

    def sanitized(self) -> "AutomationConfig":
        game_prof = self.game_profile if self.game_profile in BUILTIN_PROFILES else "performance"
        clean_procs = [str(p).strip().lower() for p in (self.game_processes or []) if str(p).strip()]
        if not clean_procs:
            clean_procs = list(DEFAULT_GAME_PROCESSES)
        clean_rules: List[AppSyncRule] = []
        for raw_r in (self.app_sync_rules or [])[:50]:
            r = raw_r.sanitized() if isinstance(raw_r, AppSyncRule) else AppSyncRule.from_dict(raw_r)
            if r.process_name:
                clean_rules.append(r)
        return AutomationConfig(
            game_mode_enabled=bool(self.game_mode_enabled),
            game_profile=game_prof,
            game_processes=clean_procs[:100],
            app_sync_rules=clean_rules,
            night_mode_enabled=bool(self.night_mode_enabled),
            night_start_hour=int(self.night_start_hour) % 24,
            night_end_hour=int(self.night_end_hour) % 24,
            night_dim_rgb_pct=max(10, min(100, int(round(self.night_dim_rgb_pct)))),
            night_turn_off_rgb=bool(self.night_turn_off_rgb),
            night_use_silent_profile=bool(self.night_use_silent_profile),
            smart_dnd=bool(self.smart_dnd),
            sound_alerts=bool(self.sound_alerts),
            prewarn_temp_c=max(32.0, min(39.5, float(self.prewarn_temp_c))),
            gpu_boost_temp_c=max(70.0, min(95.0, float(self.gpu_boost_temp_c))),
        )

    def to_dict(self) -> Dict[str, Any]:
        c = self.sanitized()
        return {
            "game_mode_enabled": c.game_mode_enabled,
            "game_profile": c.game_profile,
            "game_processes": list(c.game_processes),
            "app_sync_rules": [r.to_dict() for r in c.app_sync_rules],
            "night_mode_enabled": c.night_mode_enabled,
            "night_start_hour": c.night_start_hour,
            "night_end_hour": c.night_end_hour,
            "night_dim_rgb_pct": c.night_dim_rgb_pct,
            "night_turn_off_rgb": c.night_turn_off_rgb,
            "night_use_silent_profile": c.night_use_silent_profile,
            "smart_dnd": c.smart_dnd,
            "sound_alerts": c.sound_alerts,
            "prewarn_temp_c": c.prewarn_temp_c,
            "gpu_boost_temp_c": c.gpu_boost_temp_c,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "AutomationConfig":
        if not isinstance(data, dict):
            return cls().sanitized()
        d = cls()
        raw_procs = data.get("game_processes")
        procs = list(raw_procs) if isinstance(raw_procs, (list, tuple)) else list(d.game_processes)
        raw_rules = data.get("app_sync_rules")
        rules = (
            [AppSyncRule.from_dict(r) for r in raw_rules]
            if isinstance(raw_rules, (list, tuple))
            else []
        )
        return cls(
            game_mode_enabled=bool(data.get("game_mode_enabled", d.game_mode_enabled)),
            game_profile=str(data.get("game_profile") or d.game_profile),
            game_processes=procs,
            app_sync_rules=rules,
            night_mode_enabled=bool(data.get("night_mode_enabled", d.night_mode_enabled)),
            night_start_hour=_safe_int(data.get("night_start_hour"), d.night_start_hour),
            night_end_hour=_safe_int(data.get("night_end_hour"), d.night_end_hour),
            night_dim_rgb_pct=_safe_int(data.get("night_dim_rgb_pct"), d.night_dim_rgb_pct),
            night_turn_off_rgb=bool(data.get("night_turn_off_rgb", d.night_turn_off_rgb)),
            night_use_silent_profile=bool(
                data.get("night_use_silent_profile", d.night_use_silent_profile)
            ),
            smart_dnd=bool(data.get("smart_dnd", d.smart_dnd)),
            sound_alerts=bool(data.get("sound_alerts", d.sound_alerts)),
            prewarn_temp_c=_safe_float(data.get("prewarn_temp_c"), d.prewarn_temp_c),
            gpu_boost_temp_c=_safe_float(data.get("gpu_boost_temp_c"), d.gpu_boost_temp_c),
        ).sanitized()


@dataclass
class ControlConfig:
    """Application & daemon configuration persisted as JSON."""

    active_profile: str = "balanced"
    pump_mode: str = "curve"  # "curve" (hardware liquid temp curve) or "fixed"
    pump_fixed_duty: int = 65
    pump_curve: List[CurvePoint] = field(
        default_factory=lambda: list(BUILTIN_PROFILES["balanced"]["pump_curve"])
    )
    fan_curve: List[CurvePoint] = field(
        default_factory=lambda: list(BUILTIN_PROFILES["balanced"]["fan_curve"])
    )
    smart_device_per_channel: bool = False
    fan_channels: Dict[str, FanChannelConfig] = field(default_factory=_default_fan_channels)
    rgb: RgbLightingConfig = field(default_factory=RgbLightingConfig)
    automation: AutomationConfig = field(default_factory=AutomationConfig)
    custom_profiles: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    poll_interval_sec: float = 2.0
    emergency_temp_c: float = EMERGENCY_LIQUID_TEMP_C
    kraken_match: str = "Kraken"
    smart_device_match: str = "Smart Device V2"
    smart_device_channel: str = "sync"

    def sanitized(self) -> "ControlConfig":
        """Return a copy with all safety invariants enforced."""
        profile = self.active_profile if self.active_profile in PROFILE_LABELS else "balanced"
        pump_mode = self.pump_mode if self.pump_mode in ("curve", "fixed") else "curve"
        poll = max(1.5, min(30.0, float(self.poll_interval_sec)))
        # Never allow relaxing the hard 40°C emergency thermal ceiling!
        emergency = max(36.0, min(EMERGENCY_LIQUID_TEMP_C, float(self.emergency_temp_c)))

        clean_channels: Dict[str, FanChannelConfig] = {}
        for ch in SMART_FAN_CHANNELS:
            raw_ch = (self.fan_channels or {}).get(ch)
            if isinstance(raw_ch, FanChannelConfig):
                clean_channels[ch] = raw_ch.sanitized(DEFAULT_FAN_LABELS[ch])
            else:
                clean_channels[ch] = FanChannelConfig.from_dict(raw_ch, DEFAULT_FAN_LABELS[ch])

        clean_rgb = (
            self.rgb.sanitized()
            if isinstance(self.rgb, RgbLightingConfig)
            else RgbLightingConfig.from_dict(self.rgb)
        )
        clean_auto = (
            self.automation.sanitized()
            if isinstance(self.automation, AutomationConfig)
            else AutomationConfig.from_dict(self.automation)
        )
        # Ensure pre-warning threshold is always meaningfully below emergency threshold
        clean_auto.prewarn_temp_c = min(clean_auto.prewarn_temp_c, round(emergency - 1.5, 1))

        clean_custom: Dict[str, Dict[str, Any]] = {}
        if isinstance(self.custom_profiles, dict):
            for name, pdata in list(self.custom_profiles.items())[:25]:
                clean_name = str(name).strip()[:40]
                if clean_name and isinstance(pdata, dict):
                    clean_custom[clean_name] = {
                        "pump_curve": [
                            [t, d]
                            for t, d in sanitize_curve(
                                pdata.get("pump_curve", self.pump_curve), min_duty=MIN_PUMP_DUTY
                            )
                        ],
                        "fan_curve": [
                            [t, d]
                            for t, d in sanitize_curve(
                                pdata.get("fan_curve", self.fan_curve), min_duty=MIN_FAN_DUTY
                            )
                        ],
                        "rgb": RgbLightingConfig.from_dict(pdata.get("rgb", {})).to_dict(),
                    }

        return ControlConfig(
            active_profile=profile,
            pump_mode=pump_mode,
            pump_fixed_duty=clamp_pump_duty(self.pump_fixed_duty),
            pump_curve=sanitize_curve(self.pump_curve, min_duty=MIN_PUMP_DUTY),
            fan_curve=sanitize_curve(self.fan_curve, min_duty=MIN_FAN_DUTY),
            smart_device_per_channel=bool(self.smart_device_per_channel),
            fan_channels=clean_channels,
            rgb=clean_rgb,
            automation=clean_auto,
            custom_profiles=clean_custom,
            poll_interval_sec=poll,
            emergency_temp_c=emergency,
            kraken_match=self.kraken_match or "Kraken",
            smart_device_match=self.smart_device_match or "Smart Device V2",
            smart_device_channel=self.smart_device_channel or "sync",
        )

    def sync_fan_min_duty(self) -> int:
        """Highest calibrated min_duty across all channels so sync mode never stalls any fan."""
        floors = [MIN_FAN_DUTY]
        for ch_cfg in (self.fan_channels or {}).values():
            if isinstance(ch_cfg, FanChannelConfig):
                floors.append(max(MIN_FAN_DUTY, min(60, int(ch_cfg.min_duty))))
        return max(floors)

    def apply_profile(self, profile_key: str) -> None:
        """Load one of the built-in cooling profiles into this config."""
        if profile_key not in BUILTIN_PROFILES:
            raise ValueError(f"Bilinmeyen profil: {profile_key}")
        self.active_profile = profile_key
        self.pump_mode = "curve"
        self.pump_curve = sanitize_curve(
            BUILTIN_PROFILES[profile_key]["pump_curve"], min_duty=MIN_PUMP_DUTY
        )
        self.fan_curve = sanitize_curve(
            BUILTIN_PROFILES[profile_key]["fan_curve"], min_duty=MIN_FAN_DUTY
        )

    def save_named_profile(self, name: str) -> str:
        """Snapshot current curves & RGB under a custom named profile."""
        clean_name = name.strip()[:40]
        if not clean_name:
            raise ValueError("Profil adı boş olamaz.")
        clean = self.sanitized()
        self.custom_profiles[clean_name] = {
            "pump_curve": [[t, d] for t, d in clean.pump_curve],
            "fan_curve": [[t, d] for t, d in clean.fan_curve],
            "rgb": clean.rgb.to_dict(),
        }
        return clean_name

    def load_named_profile(self, name: str) -> None:
        """Load a previously saved custom profile safely."""
        if name not in self.custom_profiles:
            raise ValueError(f"Özel profil bulunamadı: {name}")
        pdata = self.custom_profiles[name]
        self.active_profile = "custom"
        self.pump_mode = "curve"
        self.pump_curve = sanitize_curve(pdata.get("pump_curve", self.pump_curve), min_duty=MIN_PUMP_DUTY)
        self.fan_curve = sanitize_curve(pdata.get("fan_curve", self.fan_curve), min_duty=MIN_FAN_DUTY)
        if "rgb" in pdata:
            self.rgb = RgbLightingConfig.from_dict(pdata["rgb"])

    def to_dict(self) -> Dict[str, Any]:
        clean = self.sanitized()
        return {
            "active_profile": clean.active_profile,
            "pump_mode": clean.pump_mode,
            "pump_fixed_duty": clean.pump_fixed_duty,
            "pump_curve": [[t, d] for t, d in clean.pump_curve],
            "fan_curve": [[t, d] for t, d in clean.fan_curve],
            "smart_device_per_channel": clean.smart_device_per_channel,
            "fan_channels": {ch: cfg.to_dict() for ch, cfg in clean.fan_channels.items()},
            "rgb": clean.rgb.to_dict(),
            "automation": clean.automation.to_dict(),
            "custom_profiles": clean.custom_profiles,
            "poll_interval_sec": clean.poll_interval_sec,
            "emergency_temp_c": clean.emergency_temp_c,
            "kraken_match": clean.kraken_match,
            "smart_device_match": clean.smart_device_match,
            "smart_device_channel": clean.smart_device_channel,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ControlConfig":
        if not isinstance(data, dict):
            return cls().sanitized()
        defaults = cls()
        raw_channels = data.get("fan_channels")
        if not isinstance(raw_channels, dict):
            raw_channels = {}
        fan_channels = {
            ch: FanChannelConfig.from_dict(raw_channels.get(ch), DEFAULT_FAN_LABELS[ch])
            for ch in SMART_FAN_CHANNELS
        }
        raw_pump_curve = data.get("pump_curve")
        pump_curve = raw_pump_curve if isinstance(raw_pump_curve, list) else defaults.pump_curve
        raw_fan_curve = data.get("fan_curve")
        fan_curve = raw_fan_curve if isinstance(raw_fan_curve, list) else defaults.fan_curve
        raw_custom = data.get("custom_profiles")
        custom_profiles = dict(raw_custom) if isinstance(raw_custom, dict) else {}
        return cls(
            active_profile=str(data.get("active_profile") or defaults.active_profile),
            pump_mode=str(data.get("pump_mode") or defaults.pump_mode),
            pump_fixed_duty=_safe_int(data.get("pump_fixed_duty"), defaults.pump_fixed_duty),
            pump_curve=pump_curve,
            fan_curve=fan_curve,
            smart_device_per_channel=bool(
                data.get("smart_device_per_channel", defaults.smart_device_per_channel)
            ),
            fan_channels=fan_channels,
            rgb=RgbLightingConfig.from_dict(data.get("rgb", {})),
            automation=AutomationConfig.from_dict(data.get("automation", {})),
            custom_profiles=custom_profiles,
            poll_interval_sec=_safe_float(data.get("poll_interval_sec"), defaults.poll_interval_sec),
            emergency_temp_c=_safe_float(data.get("emergency_temp_c"), defaults.emergency_temp_c),
            kraken_match=str(data.get("kraken_match") or defaults.kraken_match),
            smart_device_match=str(data.get("smart_device_match") or defaults.smart_device_match),
            smart_device_channel=str(
                data.get("smart_device_channel") or defaults.smart_device_channel
            ),
        ).sanitized()


def resolve_config_path(explicit_path: str | Path | None = None) -> Path:
    """Resolve configuration path with env override, system path, then user path."""
    if explicit_path:
        return Path(explicit_path)

    env_path = os.environ.get("NZXT_CONTROL_CONFIG")
    if env_path:
        return Path(env_path)

    if SYSTEM_CONFIG_PATH.exists():
        return SYSTEM_CONFIG_PATH

    return USER_CONFIG_PATH


def _parse_config_file(path: Path) -> ControlConfig | None:
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return None
        return ControlConfig.from_dict(raw)
    except (OSError, ValueError, TypeError):
        return None


def load_config(path: str | Path | None = None) -> ControlConfig:
    """Load config from JSON; auto-recovers from `.bak` backup before falling back to defaults."""
    cfg_path = resolve_config_path(path)
    loaded = _parse_config_file(cfg_path)
    if loaded is not None:
        return loaded

    # Power-loss corruption recovery: try last known-good `.bak` backup
    bak_path = cfg_path.with_suffix(cfg_path.suffix + ".bak")
    recovered = _parse_config_file(bak_path)
    if recovered is not None:
        return recovered

    return ControlConfig().sanitized()


def _atomic_write_with_backup(target: Path, payload: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        # Preserve previous valid config as `.bak` before replacing
        if _parse_config_file(target) is not None:
            bak_path = target.with_suffix(target.suffix + ".bak")
            try:
                shutil.copy2(target, bak_path)
                os.chmod(bak_path, 0o664)
            except OSError:
                pass
    tmp_path = target.with_suffix(".tmp")
    tmp_path.write_text(payload, encoding="utf-8")
    try:
        os.chmod(tmp_path, 0o664)
    except OSError:
        pass
    tmp_path.replace(target)


def save_config(config: ControlConfig, path: str | Path | None = None) -> Path:
    """Atomically write config JSON with `.bak` safety backup. Falls back to user path if read-only."""
    target = resolve_config_path(path)
    payload = json.dumps(config.sanitized().to_dict(), indent=2, ensure_ascii=False) + "\n"

    try:
        _atomic_write_with_backup(target, payload)
        return target
    except PermissionError:
        if path is not None or target == USER_CONFIG_PATH:
            raise
        _atomic_write_with_backup(USER_CONFIG_PATH, payload)
        return USER_CONFIG_PATH


def export_config_file(config: ControlConfig, dest_path: str | Path) -> Path:
    """Export sanitized config to an arbitrary portable JSON file."""
    dest = Path(dest_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(config.sanitized().to_dict(), indent=2, ensure_ascii=False) + "\n"
    dest.write_text(payload, encoding="utf-8")
    return dest


def import_config_file(src_path: str | Path) -> ControlConfig:
    """Import and strictly sanitize a portable JSON config file."""
    src = Path(src_path)
    raw = json.loads(src.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Geçersiz yapılandırma JSON dosyası.")
    return ControlConfig.from_dict(raw)
