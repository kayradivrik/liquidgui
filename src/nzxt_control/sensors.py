"""System sensor & telemetry readers: CPU, GPU (NVIDIA + AMD hwmon), RAM, Disk, Network, and Specs."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import time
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

GPU_HWMON_DRIVERS = ("amdgpu", "radeon", "nouveau")
GPU_HWMON_LABELS = ("edge", "junction", "gpu", "temp1")

# Module-level state for lightweight delta calculations (CPU % & Network Mbps)
_prev_proc_stat: Optional[tuple[int, int]] = None
_prev_net_bytes: Optional[tuple[float, int, int]] = None
_cached_cpu_model: Optional[str] = None
_nvidia_fail_streak: int = 0
_nvidia_backoff_until: float = 0.0


@dataclass
class SystemTemps:
    """Comprehensive system telemetry snapshot (backward-compatible fields + PC Monitoring)."""

    cpu_temp_c: Optional[float] = None
    cpu_source: str = ""
    gpu_temp_c: Optional[float] = None
    gpu_name: str = ""
    gpu_error: Optional[str] = None
    # Extended PC Monitoring metrics
    cpu_usage_pct: Optional[float] = None
    cpu_freq_mhz: Optional[int] = None
    gpu_usage_pct: Optional[float] = None
    gpu_freq_mhz: Optional[int] = None
    gpu_power_w: Optional[float] = None
    gpu_vram_used_mb: Optional[int] = None
    gpu_vram_total_mb: Optional[int] = None
    ram_used_gb: Optional[float] = None
    ram_total_gb: Optional[float] = None
    ram_pct: Optional[float] = None
    disk_used_gb: Optional[float] = None
    disk_total_gb: Optional[float] = None
    disk_pct: Optional[float] = None
    net_rx_mbps: Optional[float] = None
    net_tx_mbps: Optional[float] = None


@dataclass
class SystemSpecs:
    """Static hardware specification summary (NZXT CAM 'System Specs' equivalent)."""

    os_release: str
    kernel: str
    cpu_model: str
    cpu_cores: int
    ram_total_gb: float
    gpu_name: str
    disk_total_gb: float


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

    for sensor_name in CPU_SENSOR_PRIORITIES:
        entries = temps.get(sensor_name)
        if not entries:
            continue
        best = _pick_best_entry(entries)
        if best is not None:
            return best, f"psutil:{sensor_name}"

    for sensor_name, entries in temps.items():
        lowered = sensor_name.lower()
        if any(token in lowered for token in ("cpu", "core", "k10", "zen")):
            best = _pick_best_entry(entries)
            if best is not None:
                return best, f"psutil:{sensor_name}"

    return None, ""


def _pick_best_entry(entries: list) -> Optional[float]:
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


def read_cpu_usage_and_freq() -> tuple[Optional[float], Optional[int]]:
    """Read CPU load (%) and current frequency (MHz) via psutil or /proc + /sys."""
    global _prev_proc_stat
    usage: Optional[float] = None
    freq_mhz: Optional[int] = None

    if psutil is not None:
        try:
            usage = round(float(psutil.cpu_percent(interval=None)), 1)
            cf = psutil.cpu_freq()
            if cf and cf.current:
                freq_mhz = int(round(cf.current))
            return usage, freq_mhz
        except Exception:
            pass

    # Pure Linux /proc/stat delta fallback
    try:
        first = Path("/proc/stat").read_text(encoding="utf-8").splitlines()[0].split()
        if first[0] == "cpu":
            vals = [int(x) for x in first[1:9]]
            idle = vals[3] + vals[4]
            total = sum(vals)
            if _prev_proc_stat is not None:
                d_total = total - _prev_proc_stat[0]
                d_idle = idle - _prev_proc_stat[1]
                if d_total > 0:
                    usage = round(max(0.0, min(100.0, 100.0 * (1.0 - d_idle / d_total))), 1)
            _prev_proc_stat = (total, idle)
    except (OSError, ValueError, IndexError):
        pass

    # Frequency via cpufreq sysfs
    freq_file = Path("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq")
    if freq_file.exists():
        try:
            khz = int(freq_file.read_text(encoding="utf-8").strip())
            freq_mhz = int(round(khz / 1000.0))
        except (OSError, ValueError):
            pass

    return usage, freq_mhz


def read_memory_usage() -> tuple[Optional[float], Optional[float], Optional[float]]:
    """Read RAM (used_gb, total_gb, percent) via psutil or /proc/meminfo."""
    if psutil is not None:
        try:
            vm = psutil.virtual_memory()
            gib = 1024.0 ** 3
            return round(vm.used / gib, 1), round(vm.total / gib, 1), round(float(vm.percent), 1)
        except Exception:
            pass

    try:
        info: dict[str, int] = {}
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) >= 2:
                info[parts[0].rstrip(":")] = int(parts[1])
        total_kb = info.get("MemTotal", 0)
        avail_kb = info.get("MemAvailable", info.get("MemFree", 0))
        if total_kb > 0:
            used_kb = max(0, total_kb - avail_kb)
            gib_kb = 1024.0 * 1024.0
            return (
                round(used_kb / gib_kb, 1),
                round(total_kb / gib_kb, 1),
                round(100.0 * used_kb / total_kb, 1),
            )
    except (OSError, ValueError):
        pass

    return None, None, None


def read_disk_usage(mount_path: str = "/") -> tuple[Optional[float], Optional[float], Optional[float]]:
    """Read root filesystem (used_gb, total_gb, percent) using stdlib shutil.disk_usage."""
    try:
        du = shutil.disk_usage(mount_path)
        gib = 1024.0 ** 3
        pct = round(100.0 * du.used / du.total, 1) if du.total > 0 else 0.0
        return round(du.used / gib, 1), round(du.total / gib, 1), pct
    except OSError:
        return None, None, None


def read_network_rates(net_dev_path: Path = Path("/proc/net/dev")) -> tuple[Optional[float], Optional[float]]:
    """Read aggregate non-loopback network throughput (rx_mbps, tx_mbps)."""
    global _prev_net_bytes
    if not net_dev_path.exists():
        return None, None
    try:
        rx_total = 0
        tx_total = 0
        for line in net_dev_path.read_text(encoding="utf-8").splitlines()[2:]:
            if ":" not in line:
                continue
            iface, rest = line.split(":", 1)
            if iface.strip() == "lo":
                continue
            cols = rest.split()
            if len(cols) >= 9:
                rx_total += int(cols[0])
                tx_total += int(cols[8])
        now = time.monotonic()
        if _prev_net_bytes is not None:
            dt = now - _prev_net_bytes[0]
            if dt > 0.1:
                rx_mbps = round(max(0.0, (rx_total - _prev_net_bytes[1]) * 8.0 / (dt * 1_000_000.0)), 2)
                tx_mbps = round(max(0.0, (tx_total - _prev_net_bytes[2]) * 8.0 / (dt * 1_000_000.0)), 2)
                _prev_net_bytes = (now, rx_total, tx_total)
                return rx_mbps, tx_mbps
        _prev_net_bytes = (now, rx_total, tx_total)
    except (OSError, ValueError):
        pass
    return 0.0, 0.0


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


def _parse_optional_float(raw: str) -> Optional[float]:
    val = raw.strip()
    if not val or val.upper() in ("N/A", "[N/A]", "[NOT SUPPORTED]"):
        return None
    try:
        return float(val)
    except ValueError:
        return None


def _read_gpu_extended(
    timeout_sec: float = 2.0,
    hwmon_root: Path = Path("/sys/class/hwmon"),
) -> dict[str, object]:
    """Read NVIDIA GPU telemetry (temp, load %, MHz, W, VRAM) or fallback to AMD hwmon."""
    global _nvidia_fail_streak, _nvidia_backoff_until
    result: dict[str, object] = {
        "temp": None,
        "name": "",
        "error": None,
        "usage": None,
        "freq": None,
        "power": None,
        "vram_used": None,
        "vram_total": None,
    }
    nvidia_smi = shutil.which("nvidia-smi")
    nvidia_err: Optional[str] = None
    now_m = time.monotonic()

    if nvidia_smi and now_m >= _nvidia_backoff_until:
        try:
            proc = subprocess.run(
                [
                    nvidia_smi,
                    "--query-gpu=name,temperature.gpu,utilization.gpu,clocks.gr,power.draw,memory.used,memory.total",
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
                    t_val = _parse_optional_float(parts[1])
                    if t_val is not None:
                        _nvidia_fail_streak = 0
                        _nvidia_backoff_until = 0.0
                        result["name"] = parts[0]
                        result["temp"] = round(t_val, 1)
                        if len(parts) >= 3:
                            u = _parse_optional_float(parts[2])
                            result["usage"] = round(u, 1) if u is not None else None
                        if len(parts) >= 4:
                            f = _parse_optional_float(parts[3])
                            result["freq"] = int(round(f)) if f is not None else None
                        if len(parts) >= 5:
                            p = _parse_optional_float(parts[4])
                            result["power"] = round(p, 1) if p is not None else None
                        if len(parts) >= 7:
                            vu = _parse_optional_float(parts[5])
                            vt = _parse_optional_float(parts[6])
                            result["vram_used"] = int(round(vu)) if vu is not None else None
                            result["vram_total"] = int(round(vt)) if vt is not None else None
                        return result
                nvidia_err = f"Beklenmeyen nvidia-smi çıktısı: {first_line}"
            else:
                err = (proc.stderr or proc.stdout).strip() or f"çıkış kodu {proc.returncode}"
                nvidia_err = f"nvidia-smi hatası: {err}"
        except subprocess.TimeoutExpired:
            nvidia_err = "nvidia-smi zaman aşımına uğradı"
        except (OSError, ValueError) as exc:
            nvidia_err = f"nvidia-smi hatası: {exc}"

        _nvidia_fail_streak += 1
        if _nvidia_fail_streak >= 3:
            _nvidia_backoff_until = now_m + 60.0
    elif not nvidia_smi:
        nvidia_err = "nvidia-smi bulunamadı"
    else:
        nvidia_err = "nvidia-smi geçici bekleme modunda (ardışık hata)"

    hw_temp, hw_src = read_gpu_temp_hwmon(hwmon_root=hwmon_root)
    if hw_temp is not None:
        result["temp"] = hw_temp
        result["name"] = hw_src
        # Try reading AMD DRM busy % if present
        for card_dev in sorted(Path("/sys/class/drm").glob("card*/device")):
            busy = card_dev / "gpu_busy_percent"
            if busy.exists():
                try:
                    result["usage"] = float(busy.read_text(encoding="utf-8").strip())
                    break
                except (OSError, ValueError):
                    pass
        return result

    result["error"] = nvidia_err
    return result


def read_gpu_temperature(
    timeout_sec: float = 2.0,
    hwmon_root: Path = Path("/sys/class/hwmon"),
) -> tuple[Optional[float], str, Optional[str]]:
    """Backward-compatible helper returning (gpu_temp_c, gpu_name, gpu_error)."""
    data = _read_gpu_extended(timeout_sec=timeout_sec, hwmon_root=hwmon_root)
    return (
        data["temp"],  # type: ignore[return-value]
        str(data["name"]),
        data["error"],  # type: ignore[return-value]
    )


def read_cpu_model_name() -> str:
    """Read human-readable CPU model string from /proc/cpuinfo."""
    global _cached_cpu_model
    if _cached_cpu_model is not None:
        return _cached_cpu_model
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.lower().startswith("model name") and ":" in line:
                _cached_cpu_model = line.split(":", 1)[1].strip()
                return _cached_cpu_model
    except OSError:
        pass
    _cached_cpu_model = platform.processor() or "Linux CPU"
    return _cached_cpu_model


def read_system_specs(gpu_name_hint: str = "") -> SystemSpecs:
    """Read static hardware specifications summary."""
    os_name = "Arch Linux"
    os_rel = Path("/etc/os-release")
    if os_rel.exists():
        try:
            for line in os_rel.read_text(encoding="utf-8").splitlines():
                if line.startswith("PRETTY_NAME="):
                    os_name = line.split("=", 1)[1].strip().strip('"')
                    break
        except OSError:
            pass

    _, ram_tot, _ = read_memory_usage()
    _, disk_tot, _ = read_disk_usage()
    return SystemSpecs(
        os_release=os_name,
        kernel=platform.release(),
        cpu_model=read_cpu_model_name(),
        cpu_cores=os.cpu_count() or 1,
        ram_total_gb=ram_tot or 0.0,
        gpu_name=gpu_name_hint or "Algılanmadı",
        disk_total_gb=disk_tot or 0.0,
    )


def read_system_temps() -> SystemTemps:
    """Read CPU, GPU, RAM, Disk, and Network telemetry safely without raising."""
    cpu_temp, cpu_source = read_cpu_temperature()
    cpu_usage, cpu_freq = read_cpu_usage_and_freq()
    gpu = _read_gpu_extended()
    ram_used, ram_total, ram_pct = read_memory_usage()
    disk_used, disk_total, disk_pct = read_disk_usage()
    net_rx, net_tx = read_network_rates()

    return SystemTemps(
        cpu_temp_c=cpu_temp,
        cpu_source=cpu_source,
        gpu_temp_c=gpu["temp"],  # type: ignore[arg-type]
        gpu_name=str(gpu["name"]),
        gpu_error=gpu["error"],  # type: ignore[arg-type]
        cpu_usage_pct=cpu_usage,
        cpu_freq_mhz=cpu_freq,
        gpu_usage_pct=gpu["usage"],  # type: ignore[arg-type]
        gpu_freq_mhz=gpu["freq"],  # type: ignore[arg-type]
        gpu_power_w=gpu["power"],  # type: ignore[arg-type]
        gpu_vram_used_mb=gpu["vram_used"],  # type: ignore[arg-type]
        gpu_vram_total_mb=gpu["vram_total"],  # type: ignore[arg-type]
        ram_used_gb=ram_used,
        ram_total_gb=ram_total,
        ram_pct=ram_pct,
        disk_used_gb=disk_used,
        disk_total_gb=disk_total,
        disk_pct=disk_pct,
        net_rx_mbps=net_rx,
        net_tx_mbps=net_tx,
    )
