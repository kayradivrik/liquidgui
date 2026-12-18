"""System sensor readers for CPU (psutil / hwmon) and GPU (nvidia-smi)."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

try:
    import psutil  # type: ignore
except ImportError:  # pragma: no cover - optional runtime fallback
    psutil = None  # type: ignore

# Preferred Linux hwmon driver names for CPU package / die temperatures.
CPU_SENSOR_PRIORITIES = (
    "coretemp",       # Intel CPUs
    "k10temp",        # AMD Zen / Ryzen CPUs
    "zenpower",       # AMD Zen community driver
    "amdgpu_cpu",
    "cpu_thermal",
    "acpitz",
)

CPU_LABEL_PRIORITIES = (
    "package id 0",
    "tctl",
    "tdie",
    "cpu",
    "core 0",
)


@dataclass
class SystemTemps:
    """CPU and GPU temperature snapshot."""

    cpu_temp_c: Optional[float] = None
    cpu_source: str = ""
    gpu_temp_c: Optional[float] = None
    gpu_name: str = ""
    gpu_error: Optional[str] = None


def read_cpu_temp_psutil() -> tuple[Optional[float], str]:
    """Attempt to read CPU temperature using psutil."""
    if psutil is None or not hasattr(psutil, "sensors_temperatures"):
        return None, ""

    try:
        temps = psutil.sensors_temperatures(fahrenheit=False)
    except Exception:
        return None, ""

    if not temps:
        return None, ""

    # First check preferred CPU drivers in priority order.
    for sensor_name in CPU_SENSOR_PRIORITIES:
        entries = temps.get(sensor_name)
        if not entries:
            continue
        best = _pick_best_entry(entries)
        if best is not None:
            return best, f"psutil:{sensor_name}"

    # Fallback: check any sensor containing 'cpu' or 'core' in its key.
    for sensor_name, entries in temps.items():
        lowered = sensor_name.lower()
        if any(token in lowered for token in ("cpu", "core", "k10", "zen")):
            best = _pick_best_entry(entries)
            if best is not None:
                return best, f"psutil:{sensor_name}"

    return None, ""


def _pick_best_entry(entries: list) -> Optional[float]:
    """Select the most representative CPU temperature entry from psutil entries."""
    valid = [e for e in entries if getattr(e, "current", None) is not None and 0 < e.current < 130]
    if not valid:
        return None

    for preferred_label in CPU_LABEL_PRIORITIES:
        for entry in valid:
            label = (getattr(entry, "label", "") or "").strip().lower()
            if label == preferred_label or preferred_label in label:
                return round(float(entry.current), 1)

    return round(float(valid[0].current), 1)


def read_cpu_temp_hwmon(hwmon_root: Path = Path("/sys/class/hwmon")) -> tuple[Optional[float], str]:
    """Directly read CPU temperature from Linux /sys/class/hwmon."""
    if not hwmon_root.exists():
        return None, ""

    candidates: dict[str, list[tuple[str, float]]] = {}
    try:
        hwmon_dirs = sorted(hwmon_root.iterdir())
    except OSError:
        return None, ""

    for hwmon_dir in hwmon_dirs:
        name_file = hwmon_dir / "name"
        if not name_file.exists():
            continue
        try:
            driver = name_file.read_text(encoding="utf-8").strip().lower()
        except OSError:
            continue

        readings: list[tuple[str, float]] = []
        for temp_input in sorted(hwmon_dir.glob("temp*_input")):
            try:
                millideg = int(temp_input.read_text(encoding="utf-8").strip())
                celsius = millideg / 1000.0
            except (OSError, ValueError):
                continue

            if not (0.0 < celsius < 130.0):
                continue

            label_file = temp_input.with_name(temp_input.name.replace("_input", "_label"))
            label = ""
            if label_file.exists():
                try:
                    label = label_file.read_text(encoding="utf-8").strip().lower()
                except OSError:
                    label = ""
            readings.append((label, celsius))

        if readings:
            candidates[driver] = readings

    for preferred_driver in CPU_SENSOR_PRIORITIES:
        if preferred_driver in candidates:
            temp = _pick_best_hwmon_reading(candidates[preferred_driver])
            if temp is not None:
                return round(temp, 1), f"hwmon:{preferred_driver}"

    return None, ""


def _pick_best_hwmon_reading(readings: list[tuple[str, float]]) -> Optional[float]:
    for preferred_label in CPU_LABEL_PRIORITIES:
        for label, value in readings:
            if label == preferred_label or preferred_label in label:
                return value
    return readings[0][1] if readings else None


def read_cpu_temperature(hwmon_root: Path = Path("/sys/class/hwmon")) -> tuple[Optional[float], str]:
    """Read CPU temperature via psutil first, falling back to /sys/class/hwmon."""
    temp, source = read_cpu_temp_psutil()
    if temp is not None:
        return temp, source
    return read_cpu_temp_hwmon(hwmon_root=hwmon_root)


GPU_HWMON_DRIVERS = ("amdgpu", "radeon", "nouveau")
GPU_HWMON_LABELS = ("edge", "junction", "gpu", "temp1")


def read_gpu_temp_hwmon(hwmon_root: Path = Path("/sys/class/hwmon")) -> tuple[Optional[float], str]:
    """Read AMD/open-source GPU temperature from Linux /sys/class/hwmon."""
    if not hwmon_root.exists():
        return None, ""

    candidates: dict[str, list[tuple[str, float]]] = {}
    try:
        hwmon_dirs = sorted(hwmon_root.iterdir())
    except OSError:
        return None, ""

    for hwmon_dir in hwmon_dirs:
        name_file = hwmon_dir / "name"
        if not name_file.exists():
            continue
        try:
            driver = name_file.read_text(encoding="utf-8").strip().lower()
        except OSError:
            continue
        if driver not in GPU_HWMON_DRIVERS:
            continue

        readings: list[tuple[str, float]] = []
        for temp_input in sorted(hwmon_dir.glob("temp*_input")):
            try:
                celsius = int(temp_input.read_text(encoding="utf-8").strip()) / 1000.0
            except (OSError, ValueError):
                continue
            if not (0.0 < celsius < 130.0):
                continue
            label_file = temp_input.with_name(temp_input.name.replace("_input", "_label"))
            label = ""
            if label_file.exists():
                try:
                    label = label_file.read_text(encoding="utf-8").strip().lower()
                except OSError:
                    label = ""
            readings.append((label, celsius))
        if readings:
            candidates[driver] = readings

    for driver in GPU_HWMON_DRIVERS:
        if driver not in candidates:
            continue
        readings = candidates[driver]
        for pref in GPU_HWMON_LABELS:
            for lbl, val in readings:
                if lbl == pref or pref in lbl:
                    return round(val, 1), f"hwmon:{driver} ({lbl or 'gpu'})"
        return round(readings[0][1], 1), f"hwmon:{driver}"

    return None, ""


def read_gpu_temperature(
    timeout_sec: float = 2.0,
    hwmon_root: Path = Path("/sys/class/hwmon"),
) -> tuple[Optional[float], str, Optional[str]]:
    """Read GPU temperature via nvidia-smi first, falling back to Linux hwmon (amdgpu/radeon)."""
    nvidia_smi = shutil.which("nvidia-smi")
    nvidia_err: Optional[str] = None

    if nvidia_smi:
        try:
            proc = subprocess.run(
                [
                    nvidia_smi,
                    "--query-gpu=name,temperature.gpu",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=timeout_sec,
                check=False,
            )
            if proc.returncode == 0:
                first_line = next((line.strip() for line in proc.stdout.splitlines() if line.strip()), "")
                parts = [p.strip() for p in first_line.split(",")]
                if len(parts) >= 2:
                    return round(float(parts[1]), 1), parts[0], None
                nvidia_err = f"Beklenmeyen nvidia-smi çıktısı: {first_line}"
            else:
                err = (proc.stderr or proc.stdout).strip() or f"çıkış kodu {proc.returncode}"
                nvidia_err = f"nvidia-smi hatası: {err}"
        except subprocess.TimeoutExpired:
            nvidia_err = "nvidia-smi zaman aşımına uğradı"
        except (OSError, ValueError) as exc:
            nvidia_err = f"nvidia-smi hatası: {exc}"
    else:
        nvidia_err = "nvidia-smi bulunamadı"

    # Fallback: native Linux hwmon (AMD Radeon `amdgpu`, `radeon`, `nouveau`)
    hw_temp, hw_src = read_gpu_temp_hwmon(hwmon_root=hwmon_root)
    if hw_temp is not None:
        return hw_temp, hw_src, None

    return None, "", nvidia_err


def read_system_temps() -> SystemTemps:
    """Read both CPU and GPU temperatures safely without raising."""
    cpu_temp, cpu_source = read_cpu_temperature()
    gpu_temp, gpu_name, gpu_error = read_gpu_temperature()
    return SystemTemps(
        cpu_temp_c=cpu_temp,
        cpu_source=cpu_source,
        gpu_temp_c=gpu_temp,
        gpu_name=gpu_name,
        gpu_error=gpu_error,
    )
