"""Live History Chart, Hardware Health Score, Session Stats, CSV Recorder & Event Log tab."""

from __future__ import annotations

import time
from typing import Dict, List, Optional

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..health import HealthAssessment, HealthMonitor, HistorySample
from ..sensors import SystemTemps, read_system_specs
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

        # --- Extended PC Monitoring (CPU%, MHz, GPU%, W, VRAM, RAM, Disk, Network) ---
        pc_card = QFrame()
        pc_card.setObjectName("subCard")
        pc_layout = QVBoxLayout(pc_card)
        pc_layout.setContentsMargins(10, 8, 10, 8)
        pc_layout.setSpacing(6)

        pc_title = QLabel("Genişletilmiş PC İzleme")
        pc_title.setObjectName("subSectionTitle")
        pc_layout.addWidget(pc_title)

        pc_grid = QGridLayout()
        pc_grid.setSpacing(6)
        self.pc_cpu_lbl = QLabel("CPU: --% • -- MHz")
        self.pc_gpu_lbl = QLabel("GPU: --% • -- MHz • -- W")
        self.pc_ram_lbl = QLabel("RAM: -- / -- GB (--%)")
        self.pc_disk_lbl = QLabel("Disk (/): -- / -- GB (--%)")
        self.pc_net_lbl = QLabel("Ağ: ↓ -- Mbps  ↑ -- Mbps")
        self.pc_vram_lbl = QLabel("VRAM: -- / -- MB")
        for lbl in (
            self.pc_cpu_lbl,
            self.pc_gpu_lbl,
            self.pc_ram_lbl,
            self.pc_disk_lbl,
            self.pc_net_lbl,
            self.pc_vram_lbl,
        ):
            lbl.setObjectName("mutedLabel")
        pc_grid.addWidget(self.pc_cpu_lbl, 0, 0)
        pc_grid.addWidget(self.pc_gpu_lbl, 0, 1)
        pc_grid.addWidget(self.pc_ram_lbl, 1, 0)
        pc_grid.addWidget(self.pc_vram_lbl, 1, 1)
        pc_grid.addWidget(self.pc_disk_lbl, 2, 0)
        pc_grid.addWidget(self.pc_net_lbl, 2, 1)
        pc_layout.addLayout(pc_grid)

        self.specs_lbl = QLabel("")
        self.specs_lbl.setObjectName("mutedLabel")
        self.specs_lbl.setWordWrap(True)
        self._specs_loaded_gpu = ""
        self._refresh_specs_label("")
        pc_layout.addWidget(self.specs_lbl)
        layout.addWidget(pc_card)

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

    def _refresh_specs_label(self, gpu_name: str) -> None:
        specs = read_system_specs(gpu_name_hint=gpu_name)
        self._specs_loaded_gpu = gpu_name
        self.specs_lbl.setText(
            f"Sistem: {specs.os_release} ({specs.kernel}) • {specs.cpu_model} ({specs.cpu_cores} iş parçacığı) • "
            f"{specs.ram_total_gb:.0f} GB RAM • GPU: {specs.gpu_name}"
        )

    def update_insights(
        self,
        samples: List[HistorySample],
        monitor: HealthMonitor,
        sys_temps: SystemTemps,
        score: int,
        status_label: str,
        issues: List[str],
        rate_c_per_min: float,
        daemon_started_at: float,
        events: List[Dict[str, object]],
    ) -> None:
        self.history_chart.set_samples(samples)

        # Extended PC Monitoring readouts
        cpu_u = f"%{sys_temps.cpu_usage_pct:.0f}" if sys_temps.cpu_usage_pct is not None else "--%"
        cpu_f = f"{sys_temps.cpu_freq_mhz} MHz" if sys_temps.cpu_freq_mhz is not None else "-- MHz"
        self.pc_cpu_lbl.setText(f"CPU: {cpu_u} • {cpu_f}")

        gpu_u = f"%{sys_temps.gpu_usage_pct:.0f}" if sys_temps.gpu_usage_pct is not None else "--%"
        gpu_f = f"{sys_temps.gpu_freq_mhz} MHz" if sys_temps.gpu_freq_mhz is not None else "-- MHz"
        gpu_w = f"{sys_temps.gpu_power_w:.0f} W" if sys_temps.gpu_power_w is not None else "-- W"
        self.pc_gpu_lbl.setText(f"GPU: {gpu_u} • {gpu_f} • {gpu_w}")

        if sys_temps.gpu_vram_used_mb is not None and sys_temps.gpu_vram_total_mb is not None:
            self.pc_vram_lbl.setText(f"VRAM: {sys_temps.gpu_vram_used_mb} / {sys_temps.gpu_vram_total_mb} MB")
        else:
            self.pc_vram_lbl.setText("VRAM: —")

        if sys_temps.ram_used_gb is not None and sys_temps.ram_total_gb is not None:
            pct_t = f" (%{sys_temps.ram_pct:.0f})" if sys_temps.ram_pct is not None else ""
            self.pc_ram_lbl.setText(
                f"RAM: {sys_temps.ram_used_gb:.1f} / {sys_temps.ram_total_gb:.1f} GB{pct_t}"
            )
        if sys_temps.disk_used_gb is not None and sys_temps.disk_total_gb is not None:
            dpct_t = f" (%{sys_temps.disk_pct:.0f})" if sys_temps.disk_pct is not None else ""
            self.pc_disk_lbl.setText(
                f"Disk (/): {sys_temps.disk_used_gb:.0f} / {sys_temps.disk_total_gb:.0f} GB{dpct_t}"
            )
        if sys_temps.net_rx_mbps is not None and sys_temps.net_tx_mbps is not None:
            self.pc_net_lbl.setText(
                f"Ağ: ↓ {sys_temps.net_rx_mbps:.2f} Mbps  ↑ {sys_temps.net_tx_mbps:.2f} Mbps"
            )
        if sys_temps.gpu_name and sys_temps.gpu_name != self._specs_loaded_gpu:
            self._refresh_specs_label(sys_temps.gpu_name)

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
