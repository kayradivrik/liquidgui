"""Safe wrapper around the `liquidctl` CLI for NZXT Kraken X & Smart Device V2."""

from __future__ import annotations

import contextlib
import fcntl
import json
import math
import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence

from .rgb import (
    DYNAMIC_THERMAL_MODES,
    RGB_MODE_MAP,
    RgbChannelConfig,
    RgbLightingConfig,
    temp_to_hex_color,
)
from .safety import (
    CurvePoint,
    MAX_DUTY,
    MIN_FAN_DUTY,
    MIN_PUMP_DUTY,
    clamp_fan_duty,
    clamp_pump_duty,
    interpolate_curve,
    sanitize_curve,
)


@dataclass
class FanChannelReading:
    """Single fan channel telemetry reading."""

    name: str
    rpm: Optional[int] = None
    duty_pct: Optional[int] = None
    control_mode: str = ""


@dataclass
class KrakenStatus:
    """Parsed telemetry for an NZXT Kraken X cooler."""

    description: str = ""
    address: str = ""
    liquid_temp_c: Optional[float] = None
    pump_rpm: Optional[int] = None
    pump_duty_pct: Optional[int] = None
    # Older Kraken X2 (X42/X52/X62/X72) models also expose a fan channel directly.
    fan_rpm: Optional[int] = None
    fan_duty_pct: Optional[int] = None
    has_direct_fan: bool = False


@dataclass
class SmartDeviceStatus:
    """Parsed telemetry for an NZXT Smart Device V2."""

    description: str = ""
    address: str = ""
    fans: List[FanChannelReading] = field(default_factory=list)
    noise_db: Optional[float] = None


@dataclass
class HardwareSnapshot:
    """Combined liquidctl status result with non-fatal error reporting."""

    kraken: Optional[KrakenStatus] = None
    smart_device: Optional[SmartDeviceStatus] = None
    raw_devices: List[Dict[str, Any]] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    error: Optional[str] = None
    timestamp: float = field(default_factory=time.time)

    @property
    def ok(self) -> bool:
        return self.error is None and (self.kraken is not None or self.smart_device is not None)


@dataclass
class CommandResult:
    """Result of executing a liquidctl control command."""

    success: bool
    message: str = ""
    command: List[str] = field(default_factory=list)


@dataclass
class FanCalibrationResult:
    """Result of safe PWM Min-Start calibration on a Smart Device V2 channel."""

    channel: str
    success: bool
    recommended_min_duty: int = MIN_FAN_DUTY
    measured_rpm: Optional[int] = None
    message: str = ""


def _to_float(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (ValueError, TypeError):
        return None


def _to_int(value: Any) -> Optional[int]:
    val = _to_float(value)
    return int(round(val)) if val is not None else None


def parse_liquidctl_status_json(
    raw_json: str,
    kraken_match: str = "Kraken",
    smart_device_match: str = "Smart Device V2",
) -> HardwareSnapshot:
    """Parse `liquidctl --json status` stdout into structured NZXT telemetry.

    Never raises on unexpected JSON schemas; populates `error` or `warnings` instead.
    """
    try:
        devices = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        return HardwareSnapshot(error=f"liquidctl JSON çıktısı ayrıştırılamadı: {exc}")

    if not isinstance(devices, list):
        return HardwareSnapshot(error="liquidctl beklenmeyen bir JSON formatı döndürdü.")

    snapshot = HardwareSnapshot(raw_devices=devices)
    kraken_needle = kraken_match.lower()
    smart_needle = smart_device_match.lower()

    for dev in devices:
        if not isinstance(dev, dict):
            continue
        desc = str(dev.get("description", ""))
        desc_lower = desc.lower()
        address = str(dev.get("address", ""))
        entries = dev.get("status") or []
        if not isinstance(entries, list):
            entries = []

        if kraken_needle in desc_lower and snapshot.kraken is None:
            snapshot.kraken = _parse_kraken_device(desc, address, entries)
        elif smart_needle in desc_lower and snapshot.smart_device is None:
            snapshot.smart_device = _parse_smart_device(desc, address, entries)

    if not devices:
        snapshot.error = (
            "Hiçbir liquidctl uyumlu cihaz bulunamadı. "
            "USB bağlantılarını ve udev izinlerini (71-nzxt-liquidctl.rules) kontrol edin."
        )
    else:
        if snapshot.kraken is None:
            snapshot.warnings.append(
                f"NZXT Kraken cihazı ('{kraken_match}') bulunamadı."
            )
        if snapshot.smart_device is None:
            snapshot.warnings.append(
                f"NZXT Smart Device V2 ('{smart_device_match}') bulunamadı."
            )
        if snapshot.kraken is None and snapshot.smart_device is None:
            found_names = ", ".join(str(d.get("description", "?")) for d in devices)
            snapshot.error = (
                f"NZXT Kraken veya Smart Device V2 bulunamadı. Algılanan cihazlar: {found_names}"
            )

    return snapshot


def _parse_kraken_device(desc: str, address: str, entries: list) -> KrakenStatus:
    status = KrakenStatus(description=desc, address=address)
    for item in entries:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key", "")).strip().lower()
        val = item.get("value")

        if key == "liquid temperature":
            temp = _to_float(val)
            if temp is not None:
                status.liquid_temp_c = round(temp, 1)
        elif key == "pump speed":
            status.pump_rpm = _to_int(val)
        elif key == "pump duty":
            status.pump_duty_pct = _to_int(val)
        elif key == "fan speed":
            status.fan_rpm = _to_int(val)
            status.has_direct_fan = True
        elif key == "fan duty":
            status.fan_duty_pct = _to_int(val)
            status.has_direct_fan = True
    return status


def _parse_smart_device(desc: str, address: str, entries: list) -> SmartDeviceStatus:
    status = SmartDeviceStatus(description=desc, address=address)
    fan_map: Dict[str, FanChannelReading] = {}

    for item in entries:
        if not isinstance(item, dict):
            continue
        key_raw = str(item.get("key", "")).strip()
        key = key_raw.lower()
        val = item.get("value")

        if key == "noise level":
            status.noise_db = _to_float(val)
            continue

        if key.startswith("fan "):
            parts = key_raw.split()
            if len(parts) >= 3:
                fan_name = f"{parts[0]} {parts[1]}"  # e.g. "Fan 1"
                metric = " ".join(parts[2:]).lower()
                reading = fan_map.setdefault(fan_name, FanChannelReading(name=fan_name))
                if metric == "speed":
                    reading.rpm = _to_int(val)
                elif metric == "duty":
                    reading.duty_pct = _to_int(val)
                elif metric == "control mode":
                    reading.control_mode = str(val or "")

    status.fans = [fan_map[k] for k in sorted(fan_map.keys())]
    return status


def _default_lock_path() -> Path:
    """Use `/run/nzxt-control/liquidctl.lock` (shared with wheel) instead of sticky `/tmp`."""
    run_dir = Path("/run/nzxt-control")
    if run_dir.exists() and os.access(run_dir, os.W_OK):
        return run_dir / "liquidctl.lock"

    xdg_runtime = os.environ.get("XDG_RUNTIME_DIR")
    if xdg_runtime:
        return Path(xdg_runtime) / "nzxt-control" / "liquidctl.lock"

    return Path.home() / ".cache" / "nzxt-control" / "liquidctl.lock"


@contextlib.contextmanager
def _hid_lock(lock_path: Optional[Path] = None) -> Iterator[None]:
    """Serialize liquidctl invocations across processes without sticky `/tmp` permission issues."""
    target = lock_path or _default_lock_path()
    fh = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_CREAT | os.O_RDWR
        fd = os.open(str(target), flags, 0o664)
        try:
            os.chmod(target, 0o664)
        except OSError:
            pass
        fh = os.fdopen(fd, "r+")
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
    except OSError:
        # Never block hardware safety operations just because a lock file failed.
        if fh is not None:
            try:
                fh.close()
            except OSError:
                pass
            fh = None

    try:
        yield
    finally:
        if fh is not None:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                fh.close()
            except OSError:
                pass


class LiquidctlClient:
    """Executes liquidctl commands safely with strict failsafe clamping."""

    def __init__(
        self,
        binary: Optional[str] = None,
        kraken_match: str = "Kraken",
        smart_device_match: str = "Smart Device V2",
        smart_device_channel: str = "sync",
        timeout_sec: float = 8.0,
    ) -> None:
        self.binary = binary or shutil.which("liquidctl") or "liquidctl"
        self.kraken_match = kraken_match
        self.smart_device_match = smart_device_match
        self.smart_device_channel = smart_device_channel or "sync"
        self.timeout_sec = timeout_sec

    def _run(self, args: Sequence[str]) -> tuple[int, str, str]:
        cmd = [self.binary, *args]
        try:
            with _hid_lock():
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=self.timeout_sec,
                    check=False,
                )
            return proc.returncode, proc.stdout, proc.stderr
        except FileNotFoundError:
            return 127, "", (
                "`liquidctl` komutu bulunamadı. Arch Linux üzerinde `pacman -S liquidctl` "
                "veya `pip install liquidctl` ile kurabilirsiniz."
            )
        except subprocess.TimeoutExpired:
            return 124, "", f"liquidctl komutu zaman aşımına uğradı ({self.timeout_sec:.0f}s)."
        except OSError as exc:
            return 1, "", f"liquidctl çalıştırma hatası: {exc}"

    def initialize_all(self) -> CommandResult:
        """Run `liquidctl initialize all`."""
        args = ["initialize", "all"]
        code, out, err = self._run(args)
        if code == 0:
            return CommandResult(True, out.strip() or "Cihazlar başlatıldı.", [self.binary, *args])
        return CommandResult(False, (err or out).strip() or f"Hata kodu: {code}", [self.binary, *args])

    def get_status(self) -> HardwareSnapshot:
        """Read and parse `liquidctl --json status`."""
        code, out, err = self._run(["--json", "status"])
        if code != 0:
            msg = (err or out).strip() or f"liquidctl hata kodu {code} ile sonlandı."
            if "permission denied" in msg.lower() or "access denied" in msg.lower():
                msg += (
                    " (İzin hatası: udev kuralını yükleyin veya kullanıcıyı gerekli gruba ekleyin.)"
                )
            return HardwareSnapshot(error=msg)

        if not out.strip():
            return HardwareSnapshot(
                error="liquidctl boş çıktı döndürdü. Cihazların bağlı olduğundan emin olun."
            )

        return parse_liquidctl_status_json(
            out,
            kraken_match=self.kraken_match,
            smart_device_match=self.smart_device_match,
        )

    def set_kraken_pump_curve(self, curve: Sequence[CurvePoint]) -> CommandResult:
        """Flash a hardware liquid-temp pump curve directly to the Kraken X."""
        safe = sanitize_curve(curve, min_duty=MIN_PUMP_DUTY, enforce_emergency_point=True)
        flat_points: List[str] = []
        for temp, duty in safe:
            flat_points.extend([str(temp), str(clamp_pump_duty(duty))])

        args = ["--match", self.kraken_match, "set", "pump", "speed", *flat_points]
        code, out, err = self._run(args)
        if code == 0:
            return CommandResult(True, "Kraken pompa eğrisi donanıma yazıldı.", [self.binary, *args])
        return CommandResult(
            False,
            f"Kraken pompa eğrisi uygulanamadı: {(err or out).strip()}",
            [self.binary, *args],
        )

    def set_kraken_pump_fixed(self, duty_pct: int) -> CommandResult:
        """Set a fixed Kraken pump duty (strictly clamped >= MIN_PUMP_DUTY)."""
        safe_duty = clamp_pump_duty(duty_pct)
        args = ["--match", self.kraken_match, "set", "pump", "speed", str(safe_duty)]
        code, out, err = self._run(args)
        if code == 0:
            return CommandResult(True, f"Kraken pompa hızı %{safe_duty} yapıldı.", [self.binary, *args])
        return CommandResult(
            False,
            f"Kraken pompa hızı ayarlanamadı: {(err or out).strip()}",
            [self.binary, *args],
        )

    def set_kraken_direct_fan_curve(self, curve: Sequence[CurvePoint]) -> CommandResult:
        """Optional: flash fan curve on Kraken X2 (X42/X52/X62/X72) models with a fan header."""
        safe = sanitize_curve(curve, min_duty=MIN_FAN_DUTY, enforce_emergency_point=True)
        flat_points: List[str] = []
        for temp, duty in safe:
            flat_points.extend([str(temp), str(clamp_fan_duty(duty))])

        args = ["--match", self.kraken_match, "set", "fan", "speed", *flat_points]
        code, out, err = self._run(args)
        if code == 0:
            return CommandResult(True, "Kraken fan eğrisi uygulandı.", [self.binary, *args])
        return CommandResult(False, (err or out).strip(), [self.binary, *args])

    def set_smart_device_fan_duty(self, duty_pct: int, channel: Optional[str] = None) -> CommandResult:
        """Set Smart Device V2 fan duty (strictly clamped >= MIN_FAN_DUTY, never 0%)."""
        safe_duty = clamp_fan_duty(duty_pct)
        chan = channel or self.smart_device_channel
        args = ["--match", self.smart_device_match, "set", chan, "speed", str(safe_duty)]
        code, out, err = self._run(args)
        if code == 0:
            return CommandResult(
                True,
                f"Smart Device V2 ({chan}) fan hızı %{safe_duty} yapıldı.",
                [self.binary, *args],
            )
        return CommandResult(
            False,
            f"Smart Device V2 fan hızı ayarlanamadı: {(err or out).strip()}",
            [self.binary, *args],
        )

    def calibrate_fan_min_start(
        self,
        channel: str,
        settle_sec: float = 2.0,
        min_stable_rpm: int = 350,
        heartbeat_cb: Optional[Callable[[str], None]] = None,
        abort_temp_c: float = 37.0,
    ) -> FanCalibrationResult:
        """Safely probe minimum stable spin duty (50% down to 30%, never 0%) on Smart Device V2.

        Hardware-safety guarantees:
        - Refuses to start if liquid temperature >= abort_temp_c or pump reports 0 RPM.
        - Steps DOWNWARD (50 -> 45 -> 40 -> 35 -> 30) and stops immediately on first stall/low-RPM
          so the fan motor is not repeatedly stalled or rattled.
        - Adds a +5% dust/aging safety margin (clamped to [MIN_FAN_DUTY, 55]).
        - Monitors liquid temperature & pump RPM at every step; aborts immediately to 100% if hot.
        - Calls `heartbeat_cb` at every step so systemd WatchdogSec=30 never trips.
        - Always restores fan to safe >= 55% in a `finally` block.
        """
        chan = channel.lower()
        idx_map = {"fan1": 0, "fan2": 1, "fan3": 2}
        if chan not in idx_map:
            return FanCalibrationResult(chan, False, MIN_FAN_DUTY, None, f"Geçersiz kanal: {channel}")
        fan_idx = idx_map[chan]

        def _ping(msg: str) -> None:
            if heartbeat_cb is not None:
                try:
                    heartbeat_cb(msg)
                except Exception:
                    pass

        def _read_status() -> tuple[Optional[int], Optional[float], Optional[int]]:
            snap = self.get_status()
            rpm = (
                snap.smart_device.fans[fan_idx].rpm
                if snap.smart_device and fan_idx < len(snap.smart_device.fans)
                else None
            )
            liq = snap.kraken.liquid_temp_c if snap.kraken else None
            p_rpm = snap.kraken.pump_rpm if snap.kraken else None
            return rpm, liq, p_rpm

        # Pre-flight thermal & pump health check
        _ping(f"{chan.upper()} kalibrasyon ön kontrolü...")
        _, pre_liq, pre_pump = _read_status()
        if pre_pump is not None and pre_pump <= 0:
            return FanCalibrationResult(
                chan, False, MIN_FAN_DUTY, None, "Pompa 0 RPM iken kalibrasyon güvenlik nedeniyle engellendi."
            )
        if pre_liq is not None and pre_liq >= abort_temp_c:
            return FanCalibrationResult(
                chan,
                False,
                MIN_FAN_DUTY,
                None,
                f"Sıvı sıcaklığı yüksek ({pre_liq:.1f}°C >= {abort_temp_c:.0f}°C) — kalibrasyon güvenlik nedeniyle ertelendi.",
            )

        thermal_aborted = False
        chosen_duty = 50
        try:
            # Step 1: Verify the channel has an active spinning fan at safe 55%
            spin_res = self.set_smart_device_fan_duty(55, channel=chan)
            if not spin_res.success:
                return FanCalibrationResult(chan, False, MIN_FAN_DUTY, None, spin_res.message)
            if settle_sec > 0:
                time.sleep(settle_sec)

            baseline_rpm, liq_now, p_rpm_now = _read_status()
            if (p_rpm_now is not None and p_rpm_now <= 0) or (liq_now is not None and liq_now >= abort_temp_c + 1.5):
                thermal_aborted = True
                return FanCalibrationResult(
                    chan, False, MIN_FAN_DUTY, baseline_rpm, "Kalibrasyon sırasında sıcaklık/pompa alarmı — iptal edildi!"
                )
            if baseline_rpm is None or baseline_rpm < 150:
                return FanCalibrationResult(
                    chan,
                    False,
                    MIN_FAN_DUTY,
                    baseline_rpm,
                    f"{chan.upper()} kanalında dönen fan algılanmadı (%55 hızda RPM={baseline_rpm}).",
                )

            # Step 2: Step DOWN from 50% -> 30% so we stop immediately before motor stalls
            lowest_stable_duty = 55
            lowest_stable_rpm = baseline_rpm
            for test_duty in (50, 45, 40, 35, 30):
                _ping(f"{chan.upper()} kalibre ediliyor (%{test_duty})...")
                self.set_smart_device_fan_duty(test_duty, channel=chan)
                if settle_sec > 0:
                    time.sleep(settle_sec)
                rpm, liq_now, p_rpm_now = _read_status()
                if (p_rpm_now is not None and p_rpm_now <= 0) or (
                    liq_now is not None and liq_now >= abort_temp_c + 1.5
                ):
                    thermal_aborted = True
                    return FanCalibrationResult(
                        chan,
                        False,
                        MIN_FAN_DUTY,
                        rpm,
                        f"Kalibrasyon sırasında sıcaklık yükseldi ({liq_now}°C) — fan %100 güvenliğe alındı!",
                    )
                if rpm is not None and rpm >= min_stable_rpm:
                    lowest_stable_duty = test_duty
                    lowest_stable_rpm = rpm
                else:
                    # Stop stepping down immediately and kickstart back to 55% to prevent stall/rattle
                    self.set_smart_device_fan_duty(55, channel=chan)
                    break

            # Add +5% safety margin for fan aging/dust (if 30% was already well above min_stable_rpm, keep 30%..55%)
            margin = 0 if (lowest_stable_duty == MIN_FAN_DUTY and lowest_stable_rpm >= min_stable_rpm + 150) else 5
            chosen_duty = max(MIN_FAN_DUTY, min(55, lowest_stable_duty + margin))
            return FanCalibrationResult(
                channel=chan,
                success=True,
                recommended_min_duty=chosen_duty,
                measured_rpm=lowest_stable_rpm,
                message=(
                    f"{chan.upper()} kalibre edildi: Güvenli minimum kalkış %{chosen_duty} "
                    f"(en düşük kararlı ölçüm %{lowest_stable_duty} @ {lowest_stable_rpm} RPM)."
                ),
            )
        finally:
            restore_duty = MAX_DUTY if thermal_aborted else max(55, chosen_duty)
            self.set_smart_device_fan_duty(restore_duty, channel=chan)

    def apply_emergency_full_speed(self, has_kraken_direct_fan: bool = False) -> List[CommandResult]:
        """Force 100% speed on Kraken pump (and direct fan if present) and Smart Device V2."""
        results = [
            self.set_kraken_pump_fixed(MAX_DUTY),
            self.set_smart_device_fan_duty(MAX_DUTY, channel="sync"),
        ]
        if has_kraken_direct_fan:
            results.append(self.set_kraken_direct_fan_curve([(20, MAX_DUTY), (40, MAX_DUTY)]))
        return results

    def _build_color_args(
        self,
        match: str,
        channel: str,
        channel_cfg: RgbChannelConfig,
        liquid_temp_c: Optional[float] = None,
        cpu_temp_c: Optional[float] = None,
        gpu_temp_c: Optional[float] = None,
        allow_kraken_only: bool = True,
        is_kraken_logo: bool = False,
    ) -> List[str]:
        clean = channel_cfg.sanitized(
            allow_kraken_only=allow_kraken_only,
            is_kraken_logo=is_kraken_logo,
        )
        mode = clean.mode

        if mode in DYNAMIC_THERMAL_MODES:
            if mode == "cpu-temp":
                color_hex = temp_to_hex_color(cpu_temp_c, source="cpu", brightness_pct=clean.brightness)
            elif mode == "gpu-temp":
                color_hex = temp_to_hex_color(gpu_temp_c, source="gpu", brightness_pct=clean.brightness)
            else:
                color_hex = temp_to_hex_color(liquid_temp_c, source="liquid", brightness_pct=clean.brightness)
            return ["--match", match, "set", channel, "color", "fixed", color_hex]

        spec = RGB_MODE_MAP[mode]
        args = ["--match", match, "set", channel, "color", mode]
        if spec.max_colors > 0:
            args.extend(clean.scaled_colors())
        if spec.supports_speed:
            args.extend(["--speed", clean.speed])
        if spec.supports_direction:
            args.extend(["--direction", clean.direction])
        return args

    def set_kraken_color(
        self,
        channel: str,
        channel_cfg: RgbChannelConfig,
        liquid_temp_c: Optional[float] = None,
        cpu_temp_c: Optional[float] = None,
        gpu_temp_c: Optional[float] = None,
    ) -> CommandResult:
        """Apply an RGB lighting mode to Kraken X (`sync`, `ring`, or `logo`)."""
        chan = channel if channel in ("sync", "ring", "logo", "external") else "sync"
        args = self._build_color_args(
            self.kraken_match,
            chan,
            channel_cfg,
            liquid_temp_c=liquid_temp_c,
            cpu_temp_c=cpu_temp_c,
            gpu_temp_c=gpu_temp_c,
            allow_kraken_only=True,
            is_kraken_logo=(chan == "logo"),
        )
        code, out, err = self._run(args)
        if code == 0:
            return CommandResult(True, f"Kraken ({chan}) RGB güncellendi.", [self.binary, *args])
        return CommandResult(
            False,
            f"Kraken ({chan}) RGB uygulanamadı: {(err or out).strip()}",
            [self.binary, *args],
        )

    def set_smart_device_color(
        self,
        channel: str,
        channel_cfg: RgbChannelConfig,
        liquid_temp_c: Optional[float] = None,
        cpu_temp_c: Optional[float] = None,
        gpu_temp_c: Optional[float] = None,
    ) -> CommandResult:
        """Apply an RGB lighting mode to NZXT Smart Device V2 (`sync`, `led1`, or `led2`)."""
        chan = channel if channel in ("sync", "led1", "led2") else "sync"
        args = self._build_color_args(
            self.smart_device_match,
            chan,
            channel_cfg,
            liquid_temp_c=liquid_temp_c,
            cpu_temp_c=cpu_temp_c,
            gpu_temp_c=gpu_temp_c,
            allow_kraken_only=False,
        )
        code, out, err = self._run(args)
        if code == 0:
            return CommandResult(True, f"Smart Device V2 ({chan}) RGB güncellendi.", [self.binary, *args])
        return CommandResult(
            False,
            f"Smart Device V2 ({chan}) RGB uygulanamadı: {(err or out).strip()}",
            [self.binary, *args],
        )

    def apply_rgb_lighting(
        self,
        rgb_cfg: RgbLightingConfig,
        liquid_temp_c: Optional[float] = None,
        cpu_temp_c: Optional[float] = None,
        gpu_temp_c: Optional[float] = None,
        emergency: bool = False,
    ) -> List[CommandResult]:
        """Apply full RGB configuration (or emergency red alert / off) across Kraken & Smart Device V2."""
        clean = rgb_cfg.sanitized()

        if emergency and clean.emergency_red_alert:
            red_alert = RgbChannelConfig(mode="fixed", colors=["ff0000"], brightness=100)
            return [
                self.set_kraken_color("sync", red_alert),
                self.set_smart_device_color("sync", red_alert),
            ]

        if not clean.enabled:
            off_cfg = RgbChannelConfig(mode="off", colors=[])
            return [
                self.set_kraken_color("sync", off_cfg),
                self.set_smart_device_color("sync", off_cfg),
            ]

        kw = dict(liquid_temp_c=liquid_temp_c, cpu_temp_c=cpu_temp_c, gpu_temp_c=gpu_temp_c)
        results: List[CommandResult] = []
        if clean.kraken_sync:
            results.append(self.set_kraken_color("sync", clean.kraken_ring, **kw))
        else:
            results.append(self.set_kraken_color("ring", clean.kraken_ring, **kw))
            results.append(self.set_kraken_color("logo", clean.kraken_logo, **kw))

        if clean.smart_sync:
            results.append(self.set_smart_device_color("sync", clean.smart_led1, **kw))
        else:
            results.append(self.set_smart_device_color("led1", clean.smart_led1, **kw))
            results.append(self.set_smart_device_color("led2", clean.smart_led2, **kw))
        return results


class MockLiquidctlClient(LiquidctlClient):
    """Simulated Kraken X + Smart Device V2 client for GUI preview & testing without hardware."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._start = time.monotonic()
        self._pump_curve: List[CurvePoint] = sanitize_curve(
            [(25, 50), (30, 60), (35, 75), (40, 100)], min_duty=MIN_PUMP_DUTY
        )
        self._fixed_pump_duty: Optional[int] = None
        self._fan_duty: int = 45
        self._channel_duties: Dict[str, int] = {"fan1": 45, "fan2": 45, "fan3": 45}
        self._applied_rgb: Dict[str, List[str]] = {}
        self._override_liquid_temp: Optional[float] = None
        self._override_pump_rpm: Optional[int] = None
        self._simulated_error: Optional[str] = None
        self.init_call_count: int = 0

    def set_simulated_liquid_temp(self, temp_c: Optional[float]) -> None:
        self._override_liquid_temp = temp_c

    def set_simulated_pump_rpm(self, rpm: Optional[int]) -> None:
        self._override_pump_rpm = rpm

    def set_simulated_error(self, error: Optional[str]) -> None:
        self._simulated_error = error

    def initialize_all(self) -> CommandResult:
        self.init_call_count += 1
        return CommandResult(True, "[Simülasyon] Cihazlar başlatıldı.", ["liquidctl", "initialize", "all"])

    def get_status(self) -> HardwareSnapshot:
        if self._simulated_error:
            return HardwareSnapshot(error=self._simulated_error)

        elapsed = time.monotonic() - self._start
        if self._override_liquid_temp is not None:
            liquid_temp = round(self._override_liquid_temp, 1)
        else:
            # Smooth wave between 29.5°C and 35.5°C so the user sees live changes.
            liquid_temp = round(32.5 + 3.0 * math.sin(elapsed / 8.0), 1)

        pump_duty = (
            self._fixed_pump_duty
            if self._fixed_pump_duty is not None
            else interpolate_curve(liquid_temp, self._pump_curve, min_duty=MIN_PUMP_DUTY)
        )
        pump_rpm = (
            self._override_pump_rpm
            if self._override_pump_rpm is not None
            else int(800 + (pump_duty / 100.0) * 2000)
        )
        fan1_d = self._channel_duties["fan1"]
        fan2_d = self._channel_duties["fan2"]
        fan3_d = self._channel_duties["fan3"]
        fan1_rpm = int(400 + (fan1_d / 100.0) * 1400)
        fan2_rpm = int(390 + (fan2_d / 100.0) * 1380)
        fan3_rpm = int(350 + (fan3_d / 100.0) * 1300)

        return HardwareSnapshot(
            kraken=KrakenStatus(
                description="NZXT Kraken X (X53, X63 or X73) [Simülasyon]",
                address="/dev/hidraw-mock0",
                liquid_temp_c=liquid_temp,
                pump_rpm=pump_rpm,
                pump_duty_pct=pump_duty,
            ),
            smart_device=SmartDeviceStatus(
                description="NZXT Smart Device V2 [Simülasyon]",
                address="/dev/hidraw-mock1",
                fans=[
                    FanChannelReading(name="Fan 1", rpm=fan1_rpm, duty_pct=fan1_d, control_mode="PWM"),
                    FanChannelReading(name="Fan 2", rpm=fan2_rpm, duty_pct=fan2_d, control_mode="PWM"),
                    FanChannelReading(name="Fan 3", rpm=fan3_rpm, duty_pct=fan3_d, control_mode="PWM"),
                ],
                noise_db=48.0,
            ),
        )

    def set_kraken_pump_curve(self, curve: Sequence[CurvePoint]) -> CommandResult:
        self._fixed_pump_duty = None
        self._pump_curve = sanitize_curve(curve, min_duty=MIN_PUMP_DUTY)
        return CommandResult(True, "[Simülasyon] Kraken pompa eğrisi uygulandı.")

    def set_kraken_pump_fixed(self, duty_pct: int) -> CommandResult:
        self._fixed_pump_duty = clamp_pump_duty(duty_pct)
        return CommandResult(True, f"[Simülasyon] Kraken pompa hızı %{self._fixed_pump_duty}.")

    def set_smart_device_fan_duty(self, duty_pct: int, channel: Optional[str] = None) -> CommandResult:
        safe = clamp_fan_duty(duty_pct)
        chan = channel or self.smart_device_channel
        if chan == "sync":
            self._fan_duty = safe
            for k in self._channel_duties:
                self._channel_duties[k] = safe
        elif chan in self._channel_duties:
            self._channel_duties[chan] = safe
            self._fan_duty = max(self._channel_duties.values())
        else:
            self._fan_duty = safe
        return CommandResult(True, f"[Simülasyon] Smart Device V2 ({chan}) fan hızı %{safe}.")

    def set_kraken_color(
        self,
        channel: str,
        channel_cfg: RgbChannelConfig,
        liquid_temp_c: Optional[float] = None,
        cpu_temp_c: Optional[float] = None,
        gpu_temp_c: Optional[float] = None,
    ) -> CommandResult:
        args = self._build_color_args(
            self.kraken_match,
            channel,
            channel_cfg,
            liquid_temp_c=liquid_temp_c,
            cpu_temp_c=cpu_temp_c,
            gpu_temp_c=gpu_temp_c,
            allow_kraken_only=True,
            is_kraken_logo=(channel == "logo"),
        )
        self._applied_rgb[f"kraken:{channel}"] = args
        return CommandResult(True, f"[Simülasyon] Kraken ({channel}) RGB uygulandı.", ["liquidctl", *args])

    def set_smart_device_color(
        self,
        channel: str,
        channel_cfg: RgbChannelConfig,
        liquid_temp_c: Optional[float] = None,
        cpu_temp_c: Optional[float] = None,
        gpu_temp_c: Optional[float] = None,
    ) -> CommandResult:
        args = self._build_color_args(
            self.smart_device_match,
            channel,
            channel_cfg,
            liquid_temp_c=liquid_temp_c,
            cpu_temp_c=cpu_temp_c,
            gpu_temp_c=gpu_temp_c,
            allow_kraken_only=False,
        )
        self._applied_rgb[f"smart:{channel}"] = args
        return CommandResult(
            True, f"[Simülasyon] Smart Device V2 ({channel}) RGB uygulandı.", ["liquidctl", *args]
        )
