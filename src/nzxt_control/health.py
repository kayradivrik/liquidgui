"""Hardware health diagnostics, thermal rate-of-rise, stall detection, stats, and event logging."""

from __future__ import annotations

import csv
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Deque, Dict, List, Optional, Set, Tuple

from .liquidctl_client import HardwareSnapshot
from .sensors import SystemTemps


@dataclass
class HistorySample:
    """Single telemetry point stored in the live scrolling history ring buffer."""

    timestamp: float
    liquid_temp_c: Optional[float]
    cpu_temp_c: Optional[float]
    gpu_temp_c: Optional[float]
    pump_rpm: Optional[int]
    fan_duty_pct: Optional[int]


@dataclass
class MetricStats:
    """Running Min / Avg / Max tracker for a numeric metric."""

    minimum: Optional[float] = None
    maximum: Optional[float] = None
    total: float = 0.0
    count: int = 0

    def record(self, value: Optional[float]) -> None:
        if value is None:
            return
        v = float(value)
        if self.minimum is None or v < self.minimum:
            self.minimum = v
        if self.maximum is None or v > self.maximum:
            self.maximum = v
        self.total += v
        self.count += 1

    @property
    def average(self) -> Optional[float]:
        return round(self.total / self.count, 1) if self.count > 0 else None

    def reset(self) -> None:
        self.minimum = None
        self.maximum = None
        self.total = 0.0
        self.count = 0


@dataclass
class EventEntry:
    """Structured event log entry."""

    timestamp: float
    level: str  # "INFO", "WARNING", "CRITICAL"
    category: str
    message: str

    def to_dict(self) -> Dict[str, object]:
        return {
            "timestamp": self.timestamp,
            "level": self.level,
            "category": self.category,
            "message": self.message,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, object]) -> "EventEntry":
        return cls(
            timestamp=float(data.get("timestamp", 0.0)),
            level=str(data.get("level", "INFO")),
            category=str(data.get("category", "system")),
            message=str(data.get("message", "")),
        )


@dataclass
class HealthAssessment:
    """Computed hardware health analysis produced every tick."""

    score: int = 100
    status_label: str = "Mükemmel"
    issues: List[str] = field(default_factory=list)
    fan_stall_channels: List[str] = field(default_factory=list)
    pump_degraded: bool = False
    stuck_sensor: bool = False
    high_cpu_liquid_delta: bool = False
    liquid_rate_c_per_min: float = 0.0
    recommended_fan_boost_pct: int = 0
    gpu_fan_floor_pct: int = 0


class EventLog:
    """In-memory ring buffer event log with optional JSONL persistence."""

    def __init__(self, max_entries: int = 200) -> None:
        self._entries: Deque[EventEntry] = deque(maxlen=max_entries)

    def add(self, level: str, category: str, message: str, now: Optional[float] = None) -> EventEntry:
        entry = EventEntry(
            timestamp=time.time() if now is None else now,
            level=level.upper(),
            category=category,
            message=message,
        )
        self._entries.append(entry)
        return entry

    def recent(self, limit: int = 50) -> List[EventEntry]:
        items = list(self._entries)
        return items[-limit:]

    def clear(self) -> None:
        self._entries.clear()


class TelemetryCsvRecorder:
    """Optional CSV telemetry logger for thermal benchmarking and diagnostics."""

    HEADER = [
        "timestamp",
        "iso_time",
        "liquid_temp_c",
        "pump_rpm",
        "pump_duty_pct",
        "cpu_temp_c",
        "gpu_temp_c",
        "fan1_rpm",
        "fan2_rpm",
        "fan3_rpm",
        "profile",
        "emergency",
    ]

    def __init__(self) -> None:
        self._path: Optional[Path] = None
        self._active: bool = False

    @property
    def active(self) -> bool:
        return self._active

    @property
    def path(self) -> Optional[Path]:
        return self._path

    def start(self, log_dir: Optional[Path] = None) -> Path:
        target_dir = log_dir or (Path.home() / ".local" / "share" / "nzxt-control" / "logs")
        target_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        self._path = target_dir / f"telemetry_{stamp}.csv"
        with self._path.open("w", newline="", encoding="utf-8") as fh:
            csv.writer(fh).writerow(self.HEADER)
        self._active = True
        return self._path

    def stop(self) -> Optional[Path]:
        self._active = False
        return self._path

    def record(
        self,
        snapshot: HardwareSnapshot,
        sys_temps: SystemTemps,
        profile: str,
        emergency: bool,
    ) -> None:
        if not self._active or self._path is None:
            return
        now = time.time()
        k = snapshot.kraken
        fans = snapshot.smart_device.fans if snapshot.smart_device else []
        fan_rpms = [fans[i].rpm if i < len(fans) else "" for i in range(3)]
        row = [
            f"{now:.1f}",
            time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now)),
            k.liquid_temp_c if k and k.liquid_temp_c is not None else "",
            k.pump_rpm if k and k.pump_rpm is not None else "",
            k.pump_duty_pct if k and k.pump_duty_pct is not None else "",
            sys_temps.cpu_temp_c if sys_temps.cpu_temp_c is not None else "",
            sys_temps.gpu_temp_c if sys_temps.gpu_temp_c is not None else "",
            fan_rpms[0],
            fan_rpms[1],
            fan_rpms[2],
            profile,
            int(emergency),
        ]
        try:
            with self._path.open("a", newline="", encoding="utf-8") as fh:
                csv.writer(fh).writerow(row)
        except OSError:
            pass


class HealthMonitor:
    """Tracks hardware health indicators, dT/dt spikes, fan stalls, pump wear, and session stats."""

    def __init__(
        self,
        history_maxlen: int = 300,
        gpu_boost_temp_c: float = 83.0,
        prewarn_liquid_temp_c: float = 37.5,
    ) -> None:
        self.gpu_boost_temp_c = gpu_boost_temp_c
        self.prewarn_liquid_temp_c = prewarn_liquid_temp_c

        self.history: Deque[HistorySample] = deque(maxlen=history_maxlen)
        self._liquid_window: Deque[Tuple[float, float]] = deque(maxlen=40)
        self._seen_spinning_fans: Set[str] = set()
        self._fan_zero_streaks: Dict[str, int] = {}
        self._pump_degraded_streak: int = 0
        self._high_delta_streak: int = 0

        # Stuck sensor tracking (requires sustained high CPU heat to prevent Ryzen idle false-positives)
        self._last_liquid_val: Optional[float] = None
        self._same_liquid_since: float = 0.0
        self._cpu_min_during_same: Optional[float] = None
        self._cpu_max_during_same: Optional[float] = None
        self._high_cpu_sec_during_same: float = 0.0
        self._last_eval_ts: Optional[float] = None

        # Session statistics
        self.liquid_stats = MetricStats()
        self.cpu_stats = MetricStats()
        self.gpu_stats = MetricStats()
        self.pump_rpm_stats = MetricStats()
        self.fan_rpm_stats = MetricStats()

    def reset_stats(self) -> None:
        self.liquid_stats.reset()
        self.cpu_stats.reset()
        self.gpu_stats.reset()
        self.pump_rpm_stats.reset()
        self.fan_rpm_stats.reset()

    def reset_transient_state(self) -> None:
        """Reset rate-of-rise and stuck-sensor windows after suspend/resume."""
        self._liquid_window.clear()
        self._last_liquid_val = None
        self._same_liquid_since = 0.0
        self._cpu_min_during_same = None
        self._cpu_max_during_same = None
        self._high_cpu_sec_during_same = 0.0
        self._last_eval_ts = None
        self._fan_zero_streaks.clear()
        self._pump_degraded_streak = 0
        self._high_delta_streak = 0

    def evaluate(
        self,
        snapshot: HardwareSnapshot,
        sys_temps: SystemTemps,
        fan_duty_pct: Optional[int] = None,
        kernel_warnings: Optional[List[str]] = None,
        now: Optional[float] = None,
    ) -> HealthAssessment:
        ts = time.time() if now is None else now
        score = 100
        issues: List[str] = []
        fan_stalls: List[str] = []
        pump_degraded = False
        stuck_sensor = False
        high_delta = False
        rate_c_per_min = 0.0
        fan_boost = 0
        gpu_floor = 0

        liquid = snapshot.kraken.liquid_temp_c if snapshot.kraken else None
        pump_rpm = snapshot.kraken.pump_rpm if snapshot.kraken else None
        pump_duty = snapshot.kraken.pump_duty_pct if snapshot.kraken else None

        # Update session stats & rolling history
        self.liquid_stats.record(liquid)
        self.cpu_stats.record(sys_temps.cpu_temp_c)
        self.gpu_stats.record(sys_temps.gpu_temp_c)
        self.pump_rpm_stats.record(float(pump_rpm) if pump_rpm is not None else None)
        if snapshot.smart_device and snapshot.smart_device.fans:
            active_rpms = [f.rpm for f in snapshot.smart_device.fans if f.rpm and f.rpm > 0]
            if active_rpms:
                self.fan_rpm_stats.record(float(max(active_rpms)))

        self.history.append(
            HistorySample(
                timestamp=ts,
                liquid_temp_c=liquid,
                cpu_temp_c=sys_temps.cpu_temp_c,
                gpu_temp_c=sys_temps.gpu_temp_c,
                pump_rpm=pump_rpm,
                fan_duty_pct=fan_duty_pct,
            )
        )

        # 1. Snapshot / device error penalty
        if snapshot.error:
            score -= 40
            issues.append(f"Cihaz iletişim hatası: {snapshot.error}")

        # 2. Pump health: 0 RPM or cavitation/wear (high duty, abnormally low RPM)
        if pump_rpm is not None:
            if pump_rpm <= 0:
                score -= 60
                issues.append("KRİTİK: Pompa 0 RPM (durmuş veya güç kablosu kopuk)!")
            elif pump_duty is not None and pump_duty >= 60 and pump_rpm < 1000:
                self._pump_degraded_streak += 1
                if self._pump_degraded_streak >= 3:
                    pump_degraded = True
                    score -= 25
                    issues.append(
                        f"Pompa performans uyarısı: Görev %{pump_duty} iken hız sadece {pump_rpm} RPM "
                        "(hava kabarcığı/tıkanma riski)."
                    )
            else:
                self._pump_degraded_streak = 0

        # 3. Liquid temperature rate-of-rise (dT/dt) & pre-warning
        if liquid is not None:
            self._liquid_window.append((ts, liquid))
            # Compare against oldest sample at least 20s ago (within last 90s)
            ref = None
            for old_ts, old_temp in self._liquid_window:
                dt = ts - old_ts
                if 20.0 <= dt <= 90.0:
                    ref = (old_ts, old_temp)
                    break
            if ref is not None:
                dt_min = (ts - ref[0]) / 60.0
                if dt_min > 0:
                    rate_c_per_min = round((liquid - ref[1]) / dt_min, 2)
                    if rate_c_per_min >= 2.0 and liquid >= 32.0:
                        fan_boost = max(fan_boost, 15)
                        score -= 10
                        issues.append(
                            f"Hızlı ısınma tespit edildi (+{rate_c_per_min:.1f}°C/dk) — ön soğutma +%15 fan aktif."
                        )

            if liquid >= 40.0:
                score -= 35
                issues.append(f"Sıvı sıcaklığı kritik seviyede ({liquid:.1f}°C)!")
            elif liquid >= self.prewarn_liquid_temp_c:
                score -= 12
                issues.append(f"Sıvı sıcaklığı ön uyarı eşiğinde ({liquid:.1f}°C >= {self.prewarn_liquid_temp_c:.1f}°C).")

            # 4. Stuck / frozen sensor detection (strictly requires sustained CPU heat >= 75°C
            #    so normal idle Ryzen boost spikes never cause false-positive USB resets)
            dt_step = max(0.0, min(60.0, ts - self._last_eval_ts)) if self._last_eval_ts is not None else 0.0
            self._last_eval_ts = ts
            if self._last_liquid_val is None or abs(liquid - self._last_liquid_val) >= 0.05:
                self._last_liquid_val = liquid
                self._same_liquid_since = ts
                self._cpu_min_during_same = sys_temps.cpu_temp_c
                self._cpu_max_during_same = sys_temps.cpu_temp_c
                self._high_cpu_sec_during_same = 0.0
            else:
                if sys_temps.cpu_temp_c is not None:
                    if self._cpu_min_during_same is None or sys_temps.cpu_temp_c < self._cpu_min_during_same:
                        self._cpu_min_during_same = sys_temps.cpu_temp_c
                    if self._cpu_max_during_same is None or sys_temps.cpu_temp_c > self._cpu_max_during_same:
                        self._cpu_max_during_same = sys_temps.cpu_temp_c
                    if sys_temps.cpu_temp_c >= 75.0:
                        self._high_cpu_sec_during_same += dt_step
                frozen_sec = ts - self._same_liquid_since
                cpu_swing = (
                    (self._cpu_max_during_same - self._cpu_min_during_same)
                    if self._cpu_min_during_same is not None and self._cpu_max_during_same is not None
                    else 0.0
                )
                if frozen_sec >= 300.0 and cpu_swing >= 30.0 and self._high_cpu_sec_during_same >= 90.0:
                    stuck_sensor = True
                    score -= 20
                    issues.append(
                        f"Sıvı sensörü donmuş olabilir ({liquid:.1f}°C {int(frozen_sec)}sn sabit, CPU {cpu_swing:.0f}°C oynadı)."
                    )

        # 5. Fan stall detection (previously spinning Smart Device V2 fan drops to 0 RPM)
        if snapshot.smart_device is not None:
            for fan in snapshot.smart_device.fans:
                if fan.rpm is not None and fan.rpm >= 200:
                    self._seen_spinning_fans.add(fan.name)
                    self._fan_zero_streaks[fan.name] = 0
                elif (
                    fan.name in self._seen_spinning_fans
                    and fan.rpm is not None
                    and fan.rpm == 0
                    and (fan.duty_pct is None or fan.duty_pct >= 30)
                ):
                    streak = self._fan_zero_streaks.get(fan.name, 0) + 1
                    self._fan_zero_streaks[fan.name] = streak
                    if streak >= 2:
                        fan_stalls.append(fan.name)
                        fan_boost = max(fan_boost, 25)
                        score -= 20
                        issues.append(
                            f"Fan arızası: Smart Device {fan.name} durdu (0 RPM)! Diğer fanlar +%25 telafi ediliyor."
                        )

        # 6. CPU - Liquid delta thermal paste / coldplate mount health check
        if liquid is not None and sys_temps.cpu_temp_c is not None:
            delta = sys_temps.cpu_temp_c - liquid
            if sys_temps.cpu_temp_c >= 85.0 and liquid <= 33.0 and delta >= 53.0:
                self._high_delta_streak += 1
                if self._high_delta_streak >= 5:
                    high_delta = True
                    score -= 15
                    issues.append(
                        f"Yüksek CPU–Sıvı farkı (ΔT={delta:.0f}°C: CPU {sys_temps.cpu_temp_c:.0f}°C / Sıvı {liquid:.1f}°C). "
                        "Termal macun veya soğutucu blok temasını kontrol edin."
                    )
            else:
                self._high_delta_streak = 0

        # 7. GPU exhaust thermal floor (>= 83°C -> enforce >= 75% case/radiator fans)
        if sys_temps.gpu_temp_c is not None and sys_temps.gpu_temp_c >= self.gpu_boost_temp_c:
            gpu_floor = 80 if sys_temps.gpu_temp_c >= self.gpu_boost_temp_c + 4.0 else 75
            score -= 8
            issues.append(
                f"GPU sıcaklığı yüksek ({sys_temps.gpu_temp_c:.0f}°C >= {self.gpu_boost_temp_c:.0f}°C) — "
                f"kasa fan tabanı %{gpu_floor} uygulandı."
            )

        # 8. Kernel driver contention advisory
        if kernel_warnings:
            score -= 10

        score = max(0, min(100, score))
        if score >= 90:
            label = "Mükemmel"
        elif score >= 75:
            label = "İyi"
        elif score >= 50:
            label = "Dikkat"
        else:
            label = "Kritik"

        return HealthAssessment(
            score=score,
            status_label=label,
            issues=issues,
            fan_stall_channels=fan_stalls,
            pump_degraded=pump_degraded,
            stuck_sensor=stuck_sensor,
            high_cpu_liquid_delta=high_delta,
            liquid_rate_c_per_min=rate_c_per_min,
            recommended_fan_boost_pct=fan_boost,
            gpu_fan_floor_pct=gpu_floor,
        )
