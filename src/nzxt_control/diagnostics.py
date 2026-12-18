"""Arch Linux kernel driver conflict diagnostics (nzxt_smart2 / nzxt_kraken2)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import List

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
