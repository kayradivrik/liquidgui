"""Live History Chart, Hardware Health Score, Session Stats, CSV Recorder & Event Log tab."""

from __future__ import annotations

import time
from typing import Dict, List, Optional

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..health import HealthAssessment, HealthMonitor, HistorySample
from .history_widget import HistoryChartWidget


def _fmt_uptime(started_at: float) -> str:
    if started_at <= 0:
        return "—"
    sec = max(0, int(time.time() - started_at))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h}sa {m}dk"
    if m > 0:
        return f"{m}dk {s}sn"
    return f"{s}sn"


class InsightsTabWidget(QWidget):
    """Tab 4: Real-time telemetry charts, health score, CSV logging, events, and diagnostics."""

    reset_stats_requested = pyqtSignal()
    toggle_csv_requested = pyqtSignal()
    reinit_usb_requested = pyqtSignal()
    copy_support_bundle_requested = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 6, 0, 0)
        outer.setSpacing(8)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(2, 2, 4, 2)
        layout.setSpacing(9)

        # --- Health Score Summary Card ---
        health_card = QFrame()
        health_card.setObjectName("subCard")
        hc_layout = QHBoxLayout(health_card)
        hc_layout.setContentsMargins(12, 9, 12, 9)

        left_col = QVBoxLayout()
        left_col.setSpacing(2)
        h_title = QLabel("Sistem Soğutma Sağlık Skoru")
        h_title.setObjectName("subSectionTitle")
        self.health_detail_lbl = QLabel("Tüm bileşenler sağlıklı çalışıyor.")
        self.health_detail_lbl.setObjectName("mutedLabel")
        self.health_detail_lbl.setWordWrap(True)
        self.meta_lbl = QLabel("Isınma Hızı: +0.0°C/dk  •  Servis Süresi: —")
        self.meta_lbl.setObjectName("mutedLabel")
        left_col.addWidget(h_title)
        left_col.addWidget(self.health_detail_lbl)
        left_col.addWidget(self.meta_lbl)

        self.health_score_lbl = QLabel("%100\nMükemmel")
        self.health_score_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.health_score_lbl.setMinimumWidth(88)
        self.health_score_lbl.setStyleSheet(
            "background-color: #16261f; color: #34c77b; border: 1px solid #224234; "
            "border-radius: 6px; padding: 6px 10px; font-weight: 700; font-size: 12px;"
        )

        hc_layout.addLayout(left_col, stretch=1)
        hc_layout.addWidget(self.health_score_lbl)
        layout.addWidget(health_card)

        # --- Live Time-Series Chart ---
        self.history_chart = HistoryChartWidget()
        layout.addWidget(self.history_chart)

        # --- Session Min / Avg / Max Stats Card ---
        stats_card = QFrame()
        stats_card.setObjectName("subCard")
        st_layout = QVBoxLayout(stats_card)
        st_layout.setContentsMargins(10, 8, 10, 8)
        st_layout.setSpacing(5)

        st_hdr = QHBoxLayout()
        st_title = QLabel("Oturum İstatistikleri (Min / Ort / Maks)")
        st_title.setObjectName("subSectionTitle")
        self.reset_stats_btn = QPushButton("Sıfırla")
        self.reset_stats_btn.setObjectName("miniButton")
        self.reset_stats_btn.clicked.connect(self.reset_stats_requested.emit)
        st_hdr.addWidget(st_title)
        st_hdr.addStretch()
        st_hdr.addWidget(self.reset_stats_btn)
        st_layout.addLayout(st_hdr)

        self.stats_text = QLabel("Veri toplanıyor...")
        self.stats_text.setObjectName("mutedLabel")
        self.stats_text.setWordWrap(True)
        st_layout.addWidget(self.stats_text)
        layout.addWidget(stats_card)

        # --- Event & Alert History ---
        ev_title = QLabel("Olay ve Alarm Geçmişi")
        ev_title.setObjectName("subSectionTitle")
        layout.addWidget(ev_title)

        self.event_list = QListWidget()
        self.event_list.setObjectName("eventList")
        self.event_list.setFixedHeight(125)
        layout.addWidget(self.event_list)

        # --- Action Tools Row (CSV Recorder, Re-Init USB, Copy Support Bundle) ---
        tools = QHBoxLayout()
        tools.setSpacing(8)

        self.csv_btn = QPushButton("CSV Kaydı Başlat")
        self.csv_btn.setObjectName("secondaryButton")
        self.csv_btn.clicked.connect(self.toggle_csv_requested.emit)

        self.reinit_btn = QPushButton("USB Yeniden Başlat")
        self.reinit_btn.setObjectName("secondaryButton")
        self.reinit_btn.clicked.connect(self.reinit_usb_requested.emit)

        self.bundle_btn = QPushButton("Tanılama Raporu Kopyala")
        self.bundle_btn.setObjectName("secondaryButton")
        self.bundle_btn.clicked.connect(self.copy_support_bundle_requested.emit)

        tools.addWidget(self.csv_btn)
        tools.addWidget(self.reinit_btn)
        tools.addWidget(self.bundle_btn)
        layout.addLayout(tools)

        layout.addStretch()
        scroll.setWidget(content)
        outer.addWidget(scroll, stretch=1)

    def set_csv_recording(self, active: bool, path_str: str = "") -> None:
        if active:
            self.csv_btn.setText("CSV Kaydını Durdur")
            self.csv_btn.setToolTip(f"Kayıt dosyası: {path_str}")
        else:
            self.csv_btn.setText("CSV Kaydı Başlat")
            self.csv_btn.setToolTip("Sıcaklık ve RPM verilerini CSV olarak kaydet")

    def update_insights(
        self,
        samples: List[HistorySample],
        monitor: HealthMonitor,
        score: int,
        status_label: str,
        issues: List[str],
        rate_c_per_min: float,
        daemon_started_at: float,
        events: List[Dict[str, object]],
    ) -> None:
        self.history_chart.set_samples(samples)

        # Health badge colors (restrained, consistent with top status badge)
        if score >= 90:
            bg, fg, bd = "#16261f", "#34c77b", "#224234"
        elif score >= 75:
            bg, fg, bd = "#1a2538", "#4f8cff", "#2b3e5e"
        elif score >= 50:
            bg, fg, bd = "#272014", "#e5a039", "#4a391c"
        else:
            bg, fg, bd = "#2a1618", "#e05252", "#4d2327"
        self.health_score_lbl.setText(f"%{score}\n{status_label}")
        self.health_score_lbl.setStyleSheet(
            f"background-color: {bg}; color: {fg}; border: 1px solid {bd}; "
            "border-radius: 6px; padding: 6px 10px; font-weight: 700; font-size: 12px;"
        )

        if issues:
            self.health_detail_lbl.setText(" • ".join(issues[:3]))
        else:
            self.health_detail_lbl.setText("Pompa, fanlar ve termal sensörler sağlıklı çalışıyor.")

        sign = "+" if rate_c_per_min > 0 else ""
        self.meta_lbl.setText(
            f"Isınma Hızı: {sign}{rate_c_per_min:.2f}°C/dk  •  Servis Süresi: {_fmt_uptime(daemon_started_at)}"
        )

        # Session stats summary
        def _fmt(st, unit: str, dec: int = 1) -> str:
            if st.count == 0:
                return "—"
            if dec == 0:
                return f"{int(st.minimum)} / {int(st.average)} / {int(st.maximum)} {unit}"
            return f"{st.minimum:.1f} / {st.average:.1f} / {st.maximum:.1f} {unit}"

        self.stats_text.setText(
            f"Sıvı: {_fmt(monitor.liquid_stats, '°C')}   |   "
            f"CPU: {_fmt(monitor.cpu_stats, '°C')}\n"
            f"GPU: {_fmt(monitor.gpu_stats, '°C')}   |   "
            f"Pompa: {_fmt(monitor.pump_rpm_stats, 'RPM', 0)}"
        )

        # Event list (latest first)
        self.event_list.clear()
        for ev in reversed(events[-25:]):
            ts = float(ev.get("timestamp", 0.0))
            stamp = time.strftime("%H:%M:%S", time.localtime(ts)) if ts > 0 else "--:--:--"
            lvl = str(ev.get("level", "INFO"))
            msg = str(ev.get("message", ""))
            self.event_list.addItem(f"[{stamp}] [{lvl}] {msg}")
