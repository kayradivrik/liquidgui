"""Compact, draggable, always-on-top Mini Mode floating telemetry widget."""

from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import QPoint, Qt, pyqtSignal
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..config import PROFILE_LABELS
from ..liquidctl_client import HardwareSnapshot
from ..sensors import SystemTemps


class MiniMonitorWindow(QWidget):
    """Minimalist floating desktop widget (NZXT CAM Mini Mode equivalent)."""

    restore_main_requested = pyqtSignal()
    turbo_requested = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(
            parent,
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool,
        )
        self._drag_offset: Optional[QPoint] = None
        self.setFixedSize(262, 162)
        self.setWindowTitle("NZXT Mini Mod")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        card = QFrame()
        card.setStyleSheet(
            "QFrame { background-color: #14171d; border: 1px solid #2b313e; border-radius: 8px; }"
        )
        layout = QVBoxLayout(card)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)

        # Compact drag bar
        hdr = QHBoxLayout()
        hdr.setSpacing(6)
        title = QLabel("NZXT Control")
        title.setStyleSheet("color: #cfd5df; font-size: 11px; font-weight: 600; border: none;")

        self.restore_btn = QPushButton("Tam")
        self.restore_btn.setObjectName("miniButton")
        self.restore_btn.setFixedHeight(20)
        self.restore_btn.clicked.connect(self.restore_main_requested.emit)

        close_btn = QPushButton("×")
        close_btn.setObjectName("miniButton")
        close_btn.setFixedSize(22, 20)
        close_btn.clicked.connect(self.hide)

        hdr.addWidget(title)
        hdr.addStretch()
        hdr.addWidget(self.restore_btn)
        hdr.addWidget(close_btn)
        layout.addLayout(hdr)

        # 2x2 crisp metrics grid
        grid = QGridLayout()
        grid.setSpacing(6)
        self.liq_val, self.liq_box = self._make_cell("SIVI")
        self.pump_val, self.pump_box = self._make_cell("POMPA")
        self.cpu_val, self.cpu_box = self._make_cell("CPU")
        self.gpu_val, self.gpu_box = self._make_cell("GPU")
        grid.addWidget(self.liq_box, 0, 0)
        grid.addWidget(self.pump_box, 0, 1)
        grid.addWidget(self.cpu_box, 1, 0)
        grid.addWidget(self.gpu_box, 1, 1)
        layout.addLayout(grid)

        # Bottom micro status strip
        bot = QHBoxLayout()
        self.meta_lbl = QLabel("RAM: --% • Dengeli")
        self.meta_lbl.setStyleSheet("color: #7c8594; font-size: 10px; border: none;")
        self.turbo_btn = QPushButton("Turbo")
        self.turbo_btn.setObjectName("miniButton")
        self.turbo_btn.setFixedHeight(20)
        self.turbo_btn.clicked.connect(self.turbo_requested.emit)
        bot.addWidget(self.meta_lbl, stretch=1)
        bot.addWidget(self.turbo_btn)
        layout.addLayout(bot)

        outer.addWidget(card)

    def _make_cell(self, caption: str) -> tuple[QLabel, QFrame]:
        box = QFrame()
        box.setStyleSheet(
            "QFrame { background-color: #111318; border: 1px solid #222730; border-radius: 5px; }"
        )
        v = QVBoxLayout(box)
        v.setContentsMargins(7, 4, 7, 4)
        v.setSpacing(0)
        c = QLabel(caption)
        c.setStyleSheet("color: #7c8594; font-size: 9px; font-weight: 600; border: none;")
        val = QLabel("--")
        val.setStyleSheet("color: #f1f4f8; font-size: 14px; font-weight: 700; border: none;")
        v.addWidget(c)
        v.addWidget(val)
        return val, box

    def update_metrics(
        self,
        snapshot: HardwareSnapshot,
        sys_temps: SystemTemps,
        active_profile: str,
        emergency: bool,
        turbo_rem: int,
    ) -> None:
        k = snapshot.kraken
        if k and k.liquid_temp_c is not None:
            self.liq_val.setText(f"{k.liquid_temp_c:.1f} °C")
            color = "#e05252" if emergency else ("#e5a039" if k.liquid_temp_c >= 36.0 else "#4f8cff")
            self.liq_val.setStyleSheet(f"color: {color}; font-size: 14px; font-weight: 700; border: none;")
        else:
            self.liq_val.setText("-- °C")

        if k and k.pump_rpm is not None:
            self.pump_val.setText(f"{k.pump_rpm} RPM")
            p_col = "#e05252" if k.pump_rpm <= 0 else "#e4e7ec"
            self.pump_val.setStyleSheet(f"color: {p_col}; font-size: 13px; font-weight: 700; border: none;")
        else:
            self.pump_val.setText("-- RPM")

        if sys_temps.cpu_temp_c is not None:
            u = f" ({sys_temps.cpu_usage_pct:.0f}%)" if sys_temps.cpu_usage_pct is not None else ""
            self.cpu_val.setText(f"{sys_temps.cpu_temp_c:.0f}°C{u}")
        else:
            self.cpu_val.setText("-- °C")

        if sys_temps.gpu_temp_c is not None:
            gu = f" ({sys_temps.gpu_usage_pct:.0f}%)" if sys_temps.gpu_usage_pct is not None else ""
            self.gpu_val.setText(f"{sys_temps.gpu_temp_c:.0f}°C{gu}")
        else:
            self.gpu_val.setText("-- °C")

        ram_t = f"RAM %{sys_temps.ram_pct:.0f}" if sys_temps.ram_pct is not None else "RAM --"
        prof_t = PROFILE_LABELS.get(active_profile, active_profile)
        self.meta_lbl.setText(f"{ram_t} • {prof_t}")
        self.turbo_btn.setText(f"{turbo_rem}sn" if turbo_rem > 0 else "Turbo")

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._drag_offset = None
        event.accept()
