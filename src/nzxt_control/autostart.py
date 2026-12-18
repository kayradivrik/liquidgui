"""XDG desktop autostart manager (`~/.config/autostart/nzxt-control.desktop`)."""

from __future__ import annotations

from pathlib import Path

AUTOSTART_DIR = Path.home() / ".config" / "autostart"
AUTOSTART_FILE = AUTOSTART_DIR / "nzxt-control.desktop"

AUTOSTART_CONTENT = """[Desktop Entry]
Type=Application
Name=NZXT Control (Tepsi)
Comment=NZXT Kraken X ve Smart Device V2 izleme tepsi uygulaması
Exec=nzxt-control --minimized
Icon=utilities-system-monitor
Terminal=false
Categories=System;Monitor;
X-GNOME-Autostart-enabled=true
"""


def is_autostart_enabled(path: Path = AUTOSTART_FILE) -> bool:
    return path.exists()


def set_autostart_enabled(enabled: bool, path: Path = AUTOSTART_FILE) -> bool:
    if enabled:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(AUTOSTART_CONTENT, encoding="utf-8")
        return True
    try:
        if path.exists():
            path.unlink()
    except OSError:
        return False
    return False
