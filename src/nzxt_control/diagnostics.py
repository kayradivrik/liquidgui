"""Arch Linux kernel driver conflict & liquidctl version compatibility diagnostics."""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

MIN_SUPPORTED_LIQUIDCTL: Tuple[int, int, int] = (1, 12, 0)
MAX_VERIFIED_MAJOR: int = 1
VERSION_RE = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?")

CONFLICTING_DRIVERS = (
    (
        "nzxt_smart2",
        "nzxt-smart2",
        "NZXT Smart Device V2 çekirdek sürücüsü (`nzxt_smart2`) yüklü. "
        "`liquidctl` ile aynı USB HID aygıtı üzerinde çakışıp okuma hatasına veya fan "
        "dalgalanmasına yol açabilir. Sorun yaşarsanız "
        "`modprobe/nzxt-liquidctl-blacklist.conf` dosyasını `/etc/modprobe.d/` altına "
        "kopyalayıp sistemi yeniden başlatın.",
    ),
    (
        "nzxt_kraken2",
        "nzxt-kraken2",
        "NZXT Kraken X2 çekirdek sürücüsü (`nzxt_kraken2`) yüklü. "
        "`liquidctl` ile HID çakışması yaşarsanız `nzxt_kraken2` modülünü kara listeye "
        "almanız önerilir.",
    ),
)


@dataclass
class KernelDriverStatus:
    """Detected status of a Linux kernel driver that can contend with liquidctl."""

    module_name: str
    hid_driver_name: str
    loaded: bool
    bound_devices: List[str]
    advisory: str


def inspect_kernel_drivers(
    sys_module_root: Path = Path("/sys/module"),
    sys_hid_drivers_root: Path = Path("/sys/bus/hid/drivers"),
) -> List[KernelDriverStatus]:
    """Check whether nzxt_smart2 or nzxt_kraken2 are loaded and bound to HID devices."""
    results: List[KernelDriverStatus] = []

    for mod_name, hid_name, advisory in CONFLICTING_DRIVERS:
        loaded = (sys_module_root / mod_name).exists()
        bound: List[str] = []
        driver_dir = sys_hid_drivers_root / hid_name
        if driver_dir.exists():
            try:
                for entry in sorted(driver_dir.iterdir()):
                    # Bound HID device symlinks look like "0003:1E71:2006.0004"
                    if ":" in entry.name and entry.is_symlink():
                        bound.append(entry.name)
            except OSError:
                pass
        if loaded or bound:
            results.append(
                KernelDriverStatus(
                    module_name=mod_name,
                    hid_driver_name=hid_name,
                    loaded=loaded,
                    bound_devices=bound,
                    advisory=advisory,
                )
            )

    return results


@dataclass
class LiquidctlVersionStatus:
    """Result of checking installed `liquidctl --version` against supported schema range."""

    raw_output: str
    parsed_version: Optional[Tuple[int, int, int]]
    compatible: bool
    message: str


def parse_liquidctl_version(raw_output: str) -> Optional[Tuple[int, int, int]]:
    """Extract (major, minor, patch) tuple from `liquidctl --version` output."""
    match = VERSION_RE.search(raw_output or "")
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3) or 0))


def evaluate_liquidctl_version(raw_output: str) -> LiquidctlVersionStatus:
    """Validate whether a liquidctl version string is within the verified JSON schema range."""
    ver = parse_liquidctl_version(raw_output)
    if ver is None:
        return LiquidctlVersionStatus(
            raw_output=raw_output.strip(),
            parsed_version=None,
            compatible=False,
            message=f"liquidctl sürümü ayrıştırılamadı: '{raw_output.strip()}'",
        )

    ver_str = f"{ver[0]}.{ver[1]}.{ver[2]}"
    min_str = ".".join(str(x) for x in MIN_SUPPORTED_LIQUIDCTL)

    if ver < MIN_SUPPORTED_LIQUIDCTL:
        return LiquidctlVersionStatus(
            raw_output=raw_output.strip(),
            parsed_version=ver,
            compatible=False,
            message=(
                f"liquidctl v{ver_str} çok eski (minimum önerilen: v{min_str}). "
                "`--json status` veya Smart Device V2 desteği eksik olabilir."
            ),
        )

    if ver[0] > MAX_VERIFIED_MAJOR:
        return LiquidctlVersionStatus(
            raw_output=raw_output.strip(),
            parsed_version=ver,
            compatible=False,
            message=(
                f"liquidctl v{ver_str} büyük sürüm sıçraması içeriyor (doğrulanan aralık: v{min_str}–v1.x). "
                "`--json status` şeması değişmiş olabilir; `nzxt-control --check` çıktısını doğrulayın."
            ),
        )

    return LiquidctlVersionStatus(
        raw_output=raw_output.strip(),
        parsed_version=ver,
        compatible=True,
        message=f"liquidctl v{ver_str} uyumlu (desteklenen aralık: v{min_str}–v1.x).",
    )


def check_liquidctl_version(binary: Optional[str] = None, timeout_sec: float = 3.0) -> LiquidctlVersionStatus:
    """Run `liquidctl --version` and evaluate compatibility."""
    exe = binary or shutil.which("liquidctl")
    if not exe:
        return LiquidctlVersionStatus(
            raw_output="",
            parsed_version=None,
            compatible=False,
            message="`liquidctl` kurulu değil. Kurulum: sudo pacman -S liquidctl",
        )
    try:
        proc = subprocess.run(
            [exe, "--version"],
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
        out = (proc.stdout or proc.stderr).strip()
        if proc.returncode != 0 or not out:
            return LiquidctlVersionStatus(
                raw_output=out,
                parsed_version=None,
                compatible=False,
                message=f"`liquidctl --version` hata döndürdü (kod={proc.returncode}).",
            )
        return evaluate_liquidctl_version(out)
    except (OSError, subprocess.SubprocessError) as exc:
        return LiquidctlVersionStatus(
            raw_output="",
            parsed_version=None,
            compatible=False,
            message=f"`liquidctl --version` çalıştırılamadı: {exc}",
        )


def get_kernel_driver_warnings(
    sys_module_root: Path = Path("/sys/module"),
    sys_hid_drivers_root: Path = Path("/sys/bus/hid/drivers"),
) -> List[str]:
    """Return user-facing Turkish advisories for active/bound conflicting kernel drivers."""
    warnings: List[str] = []
    for item in inspect_kernel_drivers(sys_module_root, sys_hid_drivers_root):
        if item.bound_devices:
            warnings.append(
                f"{item.advisory} (Bağlı HID: {', '.join(item.bound_devices)})"
            )
        elif item.loaded:
            warnings.append(item.advisory)
    return warnings
