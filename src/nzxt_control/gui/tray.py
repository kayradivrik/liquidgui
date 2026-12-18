"""Minimalist QSystemTrayIcon renderer showing live liquid temperature and status ring."""

from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QBrush, QColor, QFont, QIcon, QPainter, QPen, QPixmap


def render_tray_icon(liquid_temp_c: Optional[float], state: str = "ok") -> QIcon:
    """Render a clean, restrained 64x64 dark tray badge with status ring and liquid °C."""
    size = 64
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)

    ring_colors = {
        "ok": ("#171a20", "#4f8cff"),
        "warm": ("#1c1814", "#e5a039"),
        "warning": ("#1c1814", "#e5a039"),
        "error": ("#241416", "#e05252"),
        "emergency": ("#a62626", "#ffffff"),
    }
    bg_hex, border_hex = ring_colors.get(state, ("#171a20", "#646e7d"))

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    rect = QRectF(4, 4, size - 8, size - 8)
    painter.setBrush(QBrush(QColor(bg_hex)))
    painter.setPen(QPen(QColor(border_hex), 4.5))
    painter.drawRoundedRect(rect, 14, 14)

    if state == "emergency" and liquid_temp_c is not None:
        text = f"{int(round(liquid_temp_c))}"
    elif liquid_temp_c is not None:
        text = f"{int(round(liquid_temp_c))}°"
    elif state in ("error", "emergency"):
        text = "!"
    else:
        text = "--"

    font = QFont("Sans Serif", 22 if len(text) <= 2 else 19)
    font.setBold(True)
    painter.setFont(font)
    painter.setPen(QColor("#f3f5f8"))
    painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
    painter.end()

    return QIcon(pixmap)
