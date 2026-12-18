"""Single-screen PyQt6 main window for NZXT Kraken X & Smart Device V2 control."""

from __future__ import annotations

import copy
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QCloseEvent, QColor, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QMenu,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QSystemTrayIcon,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..autostart import set_autostart_enabled
from ..cli import generate_support_bundle
from ..config import (
    BUILTIN_PROFILES,
    ControlConfig,
    PROFILE_LABELS,
    SMART_FAN_CHANNELS,
    export_config_file,
    import_config_file,
    load_config,
    save_config,
)
from ..diagnostics import get_kernel_driver_warnings
from ..health import EventLog, HealthMonitor, TelemetryCsvRecorder
from ..liquidctl_client import HardwareSnapshot, LiquidctlClient
from ..notifications import NotificationManager
from ..rgb import RGB_PRESETS
from ..safety import (
    CurvePoint,
    EMERGENCY_LIQUID_TEMP_C,
    EMERGENCY_RECOVERY_TEMP_C,
    FailsafeState,
    MAX_DUTY,
    MIN_FAN_DUTY,
    MIN_PUMP_DUTY,
    TemperatureSmoother,
    compute_target_duties,
    is_pump_stalled,
    sanitize_curve,
    should_apply_fan_duty,
)
from ..sensors import SystemTemps, read_system_temps
from ..state import (
    DaemonState,
    read_fresh_daemon_state,
    resolve_command_path,
    send_daemon_command,
    signal_daemon_reload,
)
from .curve_widget import CurvePreviewWidget
from .fan_studio import FanStudioWidget
from .insights_tab import InsightsTabWidget
from .mini_window import MiniMonitorWindow
from .rgb_studio import RgbStudioWidget
from .settings_tab import SettingsTabWidget
from .tray import render_tray_icon

CURVE_TEMPS: Tuple[int, ...] = (25, 30, 35, 38, 40)


class TelemetryWorker(QThread):
    """Background worker that reads daemon state.json (zero USB load) or falls back to direct polling."""

    data_ready = pyqtSignal(object, object, object)  # (HardwareSnapshot, SystemTemps, Optional[DaemonState])

    def __init__(
        self,
        client: LiquidctlClient,
        use_daemon_state: bool = True,
        state_path: Optional[Path] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._client = client
        self._use_daemon_state = use_daemon_state
        self._state_path = state_path

    def run(self) -> None:
        if self._use_daemon_state:
            daemon_state = read_fresh_daemon_state(self._state_path)
            if daemon_state is not None:
                self.data_ready.emit(daemon_state.snapshot, daemon_state.system_temps, daemon_state)
                return

        snapshot = self._client.get_status()
        sys_temps = read_system_temps()
        self.data_ready.emit(snapshot, sys_temps, None)


class ApplySettingsWorker(QThread):
    """Applies pump/fan/RGB settings directly when systemd daemon is not active."""

    finished_apply = pyqtSignal(bool, str)

    def __init__(
        self,
        client: LiquidctlClient,
        config: ControlConfig,
        fan_duty: int,
        liquid_temp_c: Optional[float] = None,
        cpu_temp_c: Optional[float] = None,
        gpu_temp_c: Optional[float] = None,
        emergency: bool = False,
        turbo: bool = False,
        has_kraken_fan: bool = False,
        apply_rgb: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._client = client
        self._config = config.sanitized()
        self._fan_duty = fan_duty
        self._liquid_temp_c = liquid_temp_c
        self._cpu_temp_c = cpu_temp_c
        self._gpu_temp_c = gpu_temp_c
        self._emergency = emergency
        self._turbo = turbo
        self._has_kraken_fan = has_kraken_fan
        self._apply_rgb = apply_rgb

    def run(self) -> None:
        if self._emergency or self._turbo:
            results = self._client.apply_emergency_full_speed(
                has_kraken_direct_fan=self._has_kraken_fan
            )
            if self._emergency and self._config.rgb.emergency_red_alert:
                results.extend(
                    self._client.apply_rgb_lighting(
                        self._config.rgb,
                        liquid_temp_c=self._liquid_temp_c,
                        cpu_temp_c=self._cpu_temp_c,
                        gpu_temp_c=self._gpu_temp_c,
                        emergency=True,
                    )
                )
            ok = any(r.success for r in results)
            msg = " | ".join(r.message for r in results if r.message)
            self.finished_apply.emit(ok, msg)
            return

        results = []
        if self._config.pump_mode == "fixed":
            d = self._config.pump_fixed_duty
            results.append(self._client.set_kraken_pump_curve([(20, d), (38, d), (40, MAX_DUTY)]))
        else:
            results.append(self._client.set_kraken_pump_curve(self._config.pump_curve))

        if self._config.smart_device_per_channel:
            for ch in SMART_FAN_CHANNELS:
                ch_duty = self._config.fan_channels[ch].compute_duty(
                    self._fan_duty,
                    gpu_temp_c=self._gpu_temp_c,
                    cpu_temp_c=self._cpu_temp_c,
                    liquid_temp_c=self._liquid_temp_c,
                )
                results.append(self._client.set_smart_device_fan_duty(ch_duty, channel=ch))
        else:
            safe_sync = max(self._fan_duty, self._config.sync_fan_min_duty())
            results.append(
                self._client.set_smart_device_fan_duty(
                    safe_sync, channel=self._config.smart_device_channel
                )
            )

        if self._apply_rgb:
            results.extend(
                self._client.apply_rgb_lighting(
                    self._config.rgb,
                    liquid_temp_c=self._liquid_temp_c,
                    cpu_temp_c=self._cpu_temp_c,
                    gpu_temp_c=self._gpu_temp_c,
                    emergency=False,
                )
            )

        ok = any(r.success for r in results)
        msg = " | ".join(r.message for r in results[:3] if r.message)
        self.finished_apply.emit(ok, msg)


class CalibrateFanWorker(QThread):
    """Runs safe PWM Min-Start calibration asynchronously without blocking the UI."""

    finished_calibration = pyqtSignal(object)  # FanCalibrationResult

    def __init__(self, client: LiquidctlClient, channel: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._client = client
        self._channel = channel

    def run(self) -> None:
        res = self._client.calibrate_fan_min_start(self._channel, settle_sec=2.0)
        self.finished_calibration.emit(res)


class MainWindow(QMainWindow):
    """Clean single-screen monitoring and curve control UI."""

    def __init__(
        self,
        client: LiquidctlClient,
        config_path: Optional[Path] = None,
        state_path: Optional[Path] = None,
        mock_mode: bool = False,
    ) -> None:
        super().__init__()
        self.client = client
        self.config_path = config_path
        self.state_path = state_path
        self.mock_mode = mock_mode
        self.config: ControlConfig = load_config(config_path)
        self.failsafe = FailsafeState(
            trigger_temp_c=self.config.emergency_temp_c,
            recovery_temp_c=min(EMERGENCY_RECOVERY_TEMP_C, self.config.emergency_temp_c - 2.0),
        )
        self.temp_smoother = TemperatureSmoother()
        self.notifications = NotificationManager(cooldown_sec=60.0)
        self.health_monitor = HealthMonitor(
            gpu_boost_temp_c=self.config.automation.gpu_boost_temp_c,
            prewarn_liquid_temp_c=self.config.automation.prewarn_temp_c,
        )
        self.local_events = EventLog(max_entries=100)
        self.csv_recorder = TelemetryCsvRecorder()
        self._local_turbo_until: float = 0.0

        self._daemon_state: Optional[DaemonState] = None
        self._local_kernel_warnings: List[str] = [] if mock_mode else get_kernel_driver_warnings()
        self._last_liquid_temp: Optional[float] = None
        self._last_cpu_temp: Optional[float] = None
        self._last_gpu_temp: Optional[float] = None
        self._last_pump_rpm: Optional[int] = None
        self._mini_window = MiniMonitorWindow(self)
        self._mini_window.restore_main_requested.connect(self._restore_from_mini)
        self._mini_window.turbo_requested.connect(self._on_turbo_toggle)
        self._last_has_kraken_fan: bool = False
        self._last_applied_fan_duty: Optional[int] = None
        self._was_emergency: bool = False
        self._telemetry_worker: Optional[TelemetryWorker] = None
        self._apply_worker: Optional[ApplySettingsWorker] = None
        self._pending_apply: Optional[tuple[int, bool, bool, bool]] = None
        self._calibrate_worker: Optional[CalibrateFanWorker] = None
        self._suppress_spin_signals: bool = False
        self._force_quit: bool = False
        self._tray_hint_shown: bool = False
        self._tray: Optional[QSystemTrayIcon] = None
        self._tray_status_action: Optional[QAction] = None
        self._tray_turbo_action: Optional[QAction] = None
        self._tray_profile_actions: Dict[str, QAction] = {}
        self._last_tray_alert_time: float = 0.0

        self._profile_buttons: Dict[str, QPushButton] = {}
        self._pump_spins: Dict[int, QSpinBox] = {}
        self._fan_spins: Dict[int, QSpinBox] = {}

        title = "NZXT Kraken X & Smart Device V2 Kontrol"
        if mock_mode:
            title += " [Simülasyon Modu]"
        self.setWindowTitle(title)
        self.setWindowIcon(render_tray_icon(None, "ok"))
        self.resize(1180, 740)
        self.setMinimumSize(1000, 650)

        self._build_ui()
        self._setup_tray()
        self._setup_shortcuts()
        self._load_config_into_ui()

        # Periodic polling timer
        self._timer = QTimer(self)
        self._timer.setInterval(int(self.config.poll_interval_sec * 1000))
        self._timer.timeout.connect(self._poll_telemetry)
        self._timer.start()

        # Immediate first read
        self._poll_telemetry()

    def _build_ui(self) -> None:
        root = QWidget()
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(16, 14, 16, 14)
        root_layout.setSpacing(12)

        # Top header bar
        header = QHBoxLayout()
        header.setSpacing(10)
        title_lbl = QLabel("NZXT Control")
        title_lbl.setObjectName("titleLabel")
        subtitle_lbl = QLabel("Kraken X & Smart Device V2")
        subtitle_lbl.setObjectName("subtitleLabel")

        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        title_col.addWidget(title_lbl)
        title_col.addWidget(subtitle_lbl)
        header.addLayout(title_col)
        header.addStretch()

        self.mini_btn = QPushButton("Mini Mod")
        self.mini_btn.setObjectName("turboButton")
        self.mini_btn.setToolTip("Yüzen kompakt pencereyi aç/kapat (Ctrl+M)")
        self.mini_btn.clicked.connect(self._toggle_mini_mode)
        header.addWidget(self.mini_btn)

        self.turbo_btn = QPushButton("Turbo %100")
        self.turbo_btn.setObjectName("turboButton")
        self.turbo_btn.setToolTip("5 dakika boyunca tüm fanları ve pompayı %100 yapar (Ctrl+T)")
        self.turbo_btn.clicked.connect(self._on_turbo_toggle)
        header.addWidget(self.turbo_btn)

        self.status_badge = QLabel("Bağlanıyor")
        self.status_badge.setObjectName("statusBadge")
        self.status_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.addWidget(self.status_badge)
        root_layout.addLayout(header)

        # Alert / Warning banner (hidden when everything is healthy)
        self.alert_banner = QLabel("")
        self.alert_banner.setObjectName("alertBanner")
        self.alert_banner.setWordWrap(True)
        self.alert_banner.setVisible(False)
        root_layout.addWidget(self.alert_banner)

        # Two-column main content
        columns = QHBoxLayout()
        columns.setSpacing(16)
        columns.addWidget(self._build_left_panel(), stretch=5)
        columns.addWidget(self._build_right_panel(), stretch=6)
        root_layout.addLayout(columns, stretch=1)

        # Bottom status line
        footer = QHBoxLayout()
        self.footer_status = QLabel("Hazır")
        self.footer_status.setObjectName("footerLabel")
        self.minimize_to_tray_cb = QCheckBox("Kapatınca tepsiye küçült")
        self.minimize_to_tray_cb.setObjectName("trayCheckBox")
        self.minimize_to_tray_cb.setChecked(QSystemTrayIcon.isSystemTrayAvailable())
        self.minimize_to_tray_cb.setEnabled(QSystemTrayIcon.isSystemTrayAvailable())
        self.footer_mode = QLabel("Mod: Başlatılıyor...")
        self.footer_mode.setObjectName("footerLabel")
        footer.addWidget(self.footer_status)
        footer.addStretch()
        footer.addWidget(self.minimize_to_tray_cb)
        footer.addSpacing(12)
        footer.addWidget(self.footer_mode)
        root_layout.addLayout(footer)

        self.setCentralWidget(root)

    def _setup_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return

        tray = QSystemTrayIcon(render_tray_icon(None, "ok"), self)
        tray.setToolTip("NZXT Kraken X & Smart Device V2 Kontrol")

        menu = QMenu(self)
        status_act = menu.addAction("Sıvı: --°C | Pompa: -- RPM")
        status_act.setEnabled(False)
        self._tray_status_action = status_act
        menu.addSeparator()

        toggle_action = menu.addAction("Pencereyi Göster / Gizle")
        toggle_action.triggered.connect(self._toggle_window_visibility)

        mini_action = menu.addAction("Mini Mod (Yüzen Pencere)")
        mini_action.triggered.connect(self._toggle_mini_mode)

        turbo_action = menu.addAction("Turbo %100 (5 dk)")
        turbo_action.triggered.connect(self._on_turbo_toggle)
        self._tray_turbo_action = turbo_action

        profile_menu = menu.addMenu("Soğutma Profili")
        for key in ("silent", "balanced", "performance"):
            act = profile_menu.addAction(PROFILE_LABELS[key])
            act.setCheckable(True)
            act.triggered.connect(lambda _checked, k=key: self._on_profile_selected(k))
            self._tray_profile_actions[key] = act

        rgb_menu = menu.addMenu("Hızlı RGB Teması")
        for pkey, (plabel, _pcfg) in RGB_PRESETS.items():
            act = rgb_menu.addAction(plabel)
            act.triggered.connect(lambda _c, k=pkey: self._on_tray_rgb_preset(k))

        menu.addSeparator()
        quit_action = menu.addAction("Tamamen Çık (Arka Plan Servisi Devam Eder)")
        quit_action.triggered.connect(self._quit_completely)

        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self._tray = tray

    def _setup_shortcuts(self) -> None:
        QShortcut(QKeySequence("Ctrl+1"), self, activated=lambda: self._on_profile_selected("silent"))
        QShortcut(QKeySequence("Ctrl+2"), self, activated=lambda: self._on_profile_selected("balanced"))
        QShortcut(QKeySequence("Ctrl+3"), self, activated=lambda: self._on_profile_selected("performance"))
        QShortcut(QKeySequence("Ctrl+T"), self, activated=self._on_turbo_toggle)
        QShortcut(QKeySequence("Ctrl+S"), self, activated=self._on_apply_clicked)
        QShortcut(QKeySequence("Ctrl+L"), self, activated=self._on_toggle_rgb_power)
        QShortcut(QKeySequence("Ctrl+M"), self, activated=self._toggle_mini_mode)

    def _toggle_mini_mode(self) -> None:
        if self._mini_window.isVisible():
            self._mini_window.hide()
        else:
            self._mini_window.show()
            self._mini_window.raise_()

    def _restore_from_mini(self) -> None:
        self._mini_window.hide()
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _toggle_window_visibility(self) -> None:
        if self.isVisible() and not self.isMinimized():
            self.hide()
        else:
            self.showNormal()
            self.raise_()
            self.activateWindow()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self._toggle_window_visibility()

    def _quit_completely(self) -> None:
        self._force_quit = True
        self.close()

    def _make_kpi_tile(
        self, caption: str, primary: bool = False
    ) -> Tuple[QFrame, QLabel, QLabel, QProgressBar]:
        tile = QFrame()
        tile.setObjectName("kpiCardPrimary" if primary else "kpiCard")
        v = QVBoxLayout(tile)
        v.setContentsMargins(12, 10, 12, 9)
        v.setSpacing(4)
        cap = QLabel(caption)
        cap.setObjectName("kpiCaption")
        val = QLabel("--")
        val.setObjectName("kpiValue")
        sub = QLabel("—")
        sub.setObjectName("kpiSub")
        bar = QProgressBar()
        bar.setRange(0, 100)
        bar.setValue(0)
        bar.setTextVisible(False)
        bar.setFixedHeight(3)
        bar.setStyleSheet(
            "QProgressBar { background-color: #1d222b; border: none; border-radius: 1px; }"
            "QProgressBar::chunk { background-color: #4f8cff; border-radius: 1px; }"
        )
        v.addWidget(cap)
        v.addWidget(val)
        v.addWidget(sub)
        v.addWidget(bar)
        return tile, val, sub, bar

    @staticmethod
    def _set_kpi_bar(bar: QProgressBar, pct: float, color_hex: str) -> None:
        bar.setValue(max(0, min(100, int(round(pct)))))
        bar.setStyleSheet(
            "QProgressBar { background-color: #1d222b; border: none; border-radius: 1px; }"
            f"QProgressBar::chunk {{ background-color: {color_hex}; border-radius: 1px; }}"
        )

    def _build_left_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("panelCard")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(16, 15, 16, 15)
        layout.setSpacing(12)

        sec_title = QLabel("Canlı İzleme")
        sec_title.setObjectName("sectionTitle")
        layout.addWidget(sec_title)

        # Compact 2x2 KPI strip: Sıvı (highlighted), Pompa, CPU, GPU with live thermal bars
        kpi_grid = QGridLayout()
        kpi_grid.setSpacing(9)
        t_liq, self.liquid_temp_big, self.liquid_state_lbl, self.liquid_kpi_bar = self._make_kpi_tile(
            "Sıvı Sıcaklığı", primary=True
        )
        t_pump, self.pump_kpi_val, self.pump_kpi_sub, self.pump_kpi_bar = self._make_kpi_tile("Pompa")
        t_cpu, self.cpu_kpi_val, self.cpu_kpi_sub, self.cpu_kpi_bar = self._make_kpi_tile("CPU")
        t_gpu, self.gpu_kpi_val, self.gpu_kpi_sub, self.gpu_kpi_bar = self._make_kpi_tile("GPU")
        kpi_grid.addWidget(t_liq, 0, 0)
        kpi_grid.addWidget(t_pump, 0, 1)
        kpi_grid.addWidget(t_cpu, 1, 0)
        kpi_grid.addWidget(t_gpu, 1, 1)
        layout.addLayout(kpi_grid)

        # Clean minimalist telemetry table
        self.telemetry_table = QTableWidget(0, 3)
        self.telemetry_table.setObjectName("telemetryTable")
        self.telemetry_table.setHorizontalHeaderLabels(["Kanal", "Değer", "Durum"])
        self.telemetry_table.verticalHeader().setVisible(False)
        self.telemetry_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.telemetry_table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.telemetry_table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.telemetry_table.setShowGrid(False)

        header_view = self.telemetry_table.horizontalHeader()
        header_view.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header_view.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)

        layout.addWidget(self.telemetry_table, stretch=1)

        # Device info footer
        self.device_info_lbl = QLabel("Cihazlar taranıyor...")
        self.device_info_lbl.setObjectName("mutedLabel")
        self.device_info_lbl.setWordWrap(True)
        layout.addWidget(self.device_info_lbl)

        return panel

    def _build_right_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("panelCard")
        outer_layout = QVBoxLayout(panel)
        outer_layout.setContentsMargins(14, 14, 14, 14)
        outer_layout.setSpacing(10)

        # Header row
        top_row = QHBoxLayout()
        sec_title = QLabel("Kontrol Merkezi")
        sec_title.setObjectName("sectionTitle")
        self.active_profile_lbl = QLabel("Aktif: Dengeli")
        self.active_profile_lbl.setObjectName("profileBadge")
        top_row.addWidget(sec_title)
        top_row.addStretch()
        top_row.addWidget(self.active_profile_lbl)
        outer_layout.addLayout(top_row)

        # 3-Tab Studio: Curve & Profiles | Detailed Fan & Pump | RGB & Lighting
        self.tabs = QTabWidget()
        self.tabs.setObjectName("studioTabs")

        # --- Tab 1: Curve & Quick Profiles ---
        curve_tab = QWidget()
        layout = QVBoxLayout(curve_tab)
        layout.setContentsMargins(2, 8, 2, 2)
        layout.setSpacing(10)

        profile_row = QHBoxLayout()
        profile_row.setSpacing(0)
        profile_keys = ("silent", "balanced", "performance")
        for idx, key in enumerate(profile_keys):
            btn = QPushButton(PROFILE_LABELS[key])
            btn.setCheckable(True)
            btn.setObjectName("segLeft" if idx == 0 else ("segRight" if idx == len(profile_keys) - 1 else "segMid"))
            btn.clicked.connect(lambda _checked, k=key: self._on_profile_selected(k))
            self._profile_buttons[key] = btn
            profile_row.addWidget(btn)
        layout.addLayout(profile_row)

        # Interactive Bezier drag-and-drop curve editor chart
        self.curve_widget = CurvePreviewWidget()
        self.curve_widget.point_dragged.connect(self._on_curve_point_dragged)
        layout.addWidget(self.curve_widget)

        # Curve table editor (Temperature -> Pump % & Fan %)
        curve_lbl = QLabel("Sıvı Sıcaklığına Bağlı Hız Noktaları (40°C daima %100 kilitlidir)")
        curve_lbl.setObjectName("mutedLabel")
        layout.addWidget(curve_lbl)

        self.curve_table = QTableWidget(len(CURVE_TEMPS), 3)
        self.curve_table.setObjectName("curveTable")
        self.curve_table.setHorizontalHeaderLabels(["Sıvı Sıcaklığı", "Pompa Hızı (%)", "Fan Hızı (%)"])
        self.curve_table.verticalHeader().setVisible(False)
        self.curve_table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.curve_table.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        c_header = self.curve_table.horizontalHeader()
        c_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        c_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        c_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)

        for row_idx, temp in enumerate(CURVE_TEMPS):
            is_emergency_row = temp >= int(EMERGENCY_LIQUID_TEMP_C)
            temp_item = QTableWidgetItem(
                f"{temp} °C (Acil)" if is_emergency_row else f"{temp} °C"
            )
            temp_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            if is_emergency_row:
                temp_item.setForeground(QColor("#f87171"))
            self.curve_table.setItem(row_idx, 0, temp_item)

            pump_spin = QSpinBox()
            pump_spin.setRange(MAX_DUTY if is_emergency_row else MIN_PUMP_DUTY, MAX_DUTY)
            pump_spin.setSingleStep(5)
            pump_spin.setSuffix(" %")
            pump_spin.setEnabled(not is_emergency_row)
            pump_spin.valueChanged.connect(self._on_curve_spin_changed)
            self._pump_spins[temp] = pump_spin
            self.curve_table.setCellWidget(row_idx, 1, pump_spin)

            fan_spin = QSpinBox()
            fan_spin.setRange(MAX_DUTY if is_emergency_row else MIN_FAN_DUTY, MAX_DUTY)
            fan_spin.setSingleStep(5)
            fan_spin.setSuffix(" %")
            fan_spin.setEnabled(not is_emergency_row)
            fan_spin.valueChanged.connect(self._on_curve_spin_changed)
            self._fan_spins[temp] = fan_spin
            self.curve_table.setCellWidget(row_idx, 2, fan_spin)
            self.curve_table.setRowHeight(row_idx, 32)

        self.curve_table.setFixedHeight(32 * len(CURVE_TEMPS) + 30)
        layout.addWidget(self.curve_table)

        # Action buttons (clean right-aligned CTA hierarchy)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        actions.addStretch()

        self.reset_btn = QPushButton("Varsayılana Sıfırla")
        self.reset_btn.setObjectName("secondaryButton")
        self.reset_btn.clicked.connect(self._on_reset_defaults)

        self.apply_btn = QPushButton("Eğriyi Uygula ve Kaydet")
        self.apply_btn.setObjectName("primaryButton")
        self.apply_btn.clicked.connect(self._on_apply_clicked)

        actions.addWidget(self.apply_btn)
        actions.addWidget(self.reset_btn)
        layout.addLayout(actions)

        # --- Tab 2: Detailed Fan & Pump Studio ---
        self.fan_studio = FanStudioWidget()
        self.fan_studio.apply_requested.connect(self._on_fan_studio_apply)
        self.fan_studio.identify_requested.connect(self._on_identify_fan)
        self.fan_studio.calibrate_requested.connect(self._on_calibrate_fan)

        # --- Tab 3: Detailed RGB & Lighting Studio ---
        self.rgb_studio = RgbStudioWidget()
        self.rgb_studio.apply_requested.connect(self._on_rgb_studio_apply)

        # --- Tab 4: Live History Chart, Health Score & Diagnostics ---
        self.insights_tab = InsightsTabWidget()
        self.insights_tab.reset_stats_requested.connect(self._on_reset_stats)
        self.insights_tab.toggle_csv_requested.connect(self._on_toggle_csv)
        self.insights_tab.reinit_usb_requested.connect(self._on_reinit_usb)
        self.insights_tab.copy_support_bundle_requested.connect(self._on_copy_support_bundle)

        # --- Tab 5: Automation, Gaming Alerts, Autostart & Backup ---
        self.settings_tab = SettingsTabWidget()
        self.settings_tab.apply_settings_requested.connect(self._on_settings_apply)
        self.settings_tab.test_notification_requested.connect(self._on_test_notification)
        self.settings_tab.autostart_toggled.connect(self._on_autostart_toggled)
        self.settings_tab.save_custom_profile_requested.connect(self._on_save_custom_profile)
        self.settings_tab.load_custom_profile_requested.connect(self._on_load_custom_profile)
        self.settings_tab.delete_custom_profile_requested.connect(self._on_delete_custom_profile)
        self.settings_tab.export_config_requested.connect(self._on_export_config)
        self.settings_tab.import_config_requested.connect(self._on_import_config)

        self.tabs.addTab(curve_tab, "Eğri & Profil")
        self.tabs.addTab(self.fan_studio, "Fan & Pompa")
        self.tabs.addTab(self.rgb_studio, "RGB & Işıklar")
        self.tabs.addTab(self.insights_tab, "Grafik & Sağlık")
        self.tabs.addTab(self.settings_tab, "Otomasyon")
        outer_layout.addWidget(self.tabs, stretch=1)

        return panel

    def _load_config_into_ui(self) -> None:
        self._suppress_spin_signals = True
        try:
            pump_map = dict(self.config.pump_curve)
            fan_map = dict(self.config.fan_curve)

            for temp in CURVE_TEMPS:
                p_val = pump_map.get(temp)
                f_val = fan_map.get(temp)
                if p_val is None or f_val is None:
                    p_calc, f_calc, _ = compute_target_duties(
                        float(temp), self.config.pump_curve, self.config.fan_curve
                    )
                    p_val = p_val if p_val is not None else p_calc
                    f_val = f_val if f_val is not None else f_calc
                if temp >= int(EMERGENCY_LIQUID_TEMP_C):
                    p_val = MAX_DUTY
                    f_val = MAX_DUTY
                self._pump_spins[temp].setValue(int(p_val))
                self._fan_spins[temp].setValue(int(f_val))
        finally:
            self._suppress_spin_signals = False

        self._update_profile_buttons(self.config.active_profile)
        self._refresh_curve_preview()
        self.fan_studio.load_from_config(self.config)
        self.rgb_studio.load_from_rgb(self.config.rgb)
        self.settings_tab.load_from_config(self.config)

    def _update_profile_buttons(self, active_profile: str) -> None:
        for key, btn in self._profile_buttons.items():
            btn.setChecked(key == active_profile)
        for key, act in self._tray_profile_actions.items():
            act.setChecked(key == active_profile)
        label = PROFILE_LABELS.get(active_profile, "Özel")
        self.active_profile_lbl.setText(f"Aktif: {label}")

    def _read_curves_from_ui(self) -> Tuple[List[CurvePoint], List[CurvePoint]]:
        raw_pump = [(t, self._pump_spins[t].value()) for t in CURVE_TEMPS]
        raw_fan = [(t, self._fan_spins[t].value()) for t in CURVE_TEMPS]
        return (
            sanitize_curve(raw_pump, min_duty=MIN_PUMP_DUTY),
            sanitize_curve(raw_fan, min_duty=MIN_FAN_DUTY),
        )

    def _refresh_curve_preview(self) -> None:
        pump_curve, fan_curve = self._read_curves_from_ui()
        self.curve_widget.set_curves(
            pump_curve=pump_curve,
            fan_curve=fan_curve,
            emergency_temp=self.config.emergency_temp_c,
        )

    def _on_curve_spin_changed(self) -> None:
        if self._suppress_spin_signals:
            return
        self.config.active_profile = "custom"
        self._update_profile_buttons("custom")
        self._refresh_curve_preview()

    def _on_curve_point_dragged(self, kind: str, temp_c: int, duty_pct: int) -> None:
        """Sync direct mouse drag on the curve chart back to the corresponding spinbox."""
        spin = self._pump_spins.get(temp_c) if kind == "pump" else self._fan_spins.get(temp_c)
        if spin is not None and spin.isEnabled():
            spin.setValue(int(duty_pct))

    def _on_profile_selected(self, profile_key: str) -> None:
        if profile_key not in BUILTIN_PROFILES:
            return
        self.config.apply_profile(profile_key)
        self._load_config_into_ui()
        self._save_and_apply_config()

    def _on_reset_defaults(self) -> None:
        self.config.apply_profile("balanced")
        self._load_config_into_ui()
        self._save_and_apply_config()

    def _on_apply_clicked(self) -> None:
        pump_curve, fan_curve = self._read_curves_from_ui()
        self.config.pump_curve = pump_curve
        self.config.fan_curve = fan_curve
        self._load_config_into_ui()
        self._save_and_apply_config(apply_rgb=False)

    def _on_fan_studio_apply(self) -> None:
        self.fan_studio.write_to_config(self.config)
        self.config = self.config.sanitized()
        self._load_config_into_ui()
        self._save_and_apply_config(apply_rgb=False)

    def _on_identify_fan(self, channel: str) -> None:
        if channel not in SMART_FAN_CHANNELS:
            return
        if self._was_emergency or (self._daemon_state and self._daemon_state.emergency_active):
            self.footer_status.setText("Acil durum aktifken fan tanıma güvenlik nedeniyle engellendi.")
            return
        if self._last_liquid_temp is not None and self._last_liquid_temp >= 37.0:
            self.footer_status.setText(
                f"Sıvı sıcaklığı yüksek ({self._last_liquid_temp:.1f}°C) — fan tanıma ertelendi."
            )
            return
        cmd_path = resolve_command_path(self.state_path.parent if self.state_path else None)
        if self._daemon_state is not None and not self.mock_mode:
            send_daemon_command(
                "identify_fan",
                {"channel": channel, "duration_sec": 5},
                command_path=cmd_path,
            )
            self.footer_status.setText(f"Fan tanıma: {channel.upper()} 5 saniye %85 hızında dönüyor.")
        else:
            for ch in SMART_FAN_CHANNELS:
                ch_floor = max(40, self.config.fan_channels[ch].min_duty)
                self.client.set_smart_device_fan_duty(85 if ch == channel else ch_floor, channel=ch)
            self._last_applied_fan_duty = None
            self.footer_status.setText(f"Fan tanıma: {channel.upper()} 5 saniye %85 hızında dönüyor.")
            QTimer.singleShot(5000, self._poll_telemetry)

    def _on_calibrate_fan(self, channel: str) -> None:
        if channel not in SMART_FAN_CHANNELS:
            return
        if self._was_emergency or (self._daemon_state and self._daemon_state.emergency_active):
            self.footer_status.setText("Acil durum aktifken fan kalibrasyonu güvenlik nedeniyle engellendi.")
            return
        if self._last_liquid_temp is not None and self._last_liquid_temp >= 37.0:
            self.footer_status.setText(
                f"Sıvı sıcaklığı yüksek ({self._last_liquid_temp:.1f}°C) — kalibrasyon ertelendi."
            )
            return
        if self._daemon_state is not None and not self.mock_mode:
            cmd_path = resolve_command_path(self.state_path.parent if self.state_path else None)
            send_daemon_command(
                "calibrate_fan",
                {"channel": channel, "settle_sec": 2.0},
                command_path=cmd_path,
            )
            self.footer_status.setText(
                f"{channel.upper()} kalibrasyonu servise iletildi (~12sn, Olay Günlüğü'nden izleyin)..."
            )
            return
        if self._calibrate_worker is not None and self._calibrate_worker.isRunning():
            return
        self.footer_status.setText(
            f"{channel.upper()} PWM Min-Start kalibrasyonu yapılıyor (%30–%50 güvenli aralık)..."
        )
        self._calibrate_worker = CalibrateFanWorker(self.client, channel, parent=self)
        self._calibrate_worker.finished_calibration.connect(self._on_calibrate_finished)
        self._calibrate_worker.start()

    def _on_calibrate_finished(self, result: object) -> None:
        msg = getattr(result, "message", "Kalibrasyon tamamlandı.")
        ok = bool(getattr(result, "success", False))
        ch = str(getattr(result, "channel", ""))
        rec = int(getattr(result, "recommended_min_duty", MIN_FAN_DUTY))
        if ok and ch in self.config.fan_channels:
            self.config.fan_channels[ch].min_duty = rec
            self.config = self.config.sanitized()
            self._load_config_into_ui()
            self._save_and_apply_config(apply_rgb=False)
        self.footer_status.setText(msg)

    def _on_rgb_studio_apply(self) -> None:
        self.config.rgb = self.rgb_studio.to_rgb_config()
        self.config = self.config.sanitized()
        self._save_and_apply_config(apply_rgb=True)

    def _on_tray_rgb_preset(self, preset_key: str) -> None:
        if preset_key not in RGB_PRESETS:
            return
        self.config.rgb = copy.deepcopy(RGB_PRESETS[preset_key][1])
        self.rgb_studio.load_from_rgb(self.config.rgb)
        self._save_and_apply_config(apply_rgb=True)

    def _on_toggle_rgb_power(self) -> None:
        self.config.rgb.enabled = not self.config.rgb.enabled
        self.rgb_studio.load_from_rgb(self.config.rgb)
        self._save_and_apply_config(apply_rgb=True)

    def _on_turbo_toggle(self) -> None:
        cmd_path = resolve_command_path(self.state_path.parent if self.state_path else None)
        if self._daemon_state is not None and not self.mock_mode:
            if self._daemon_state.turbo_remaining_sec > 0:
                send_daemon_command("cancel_turbo", {}, command_path=cmd_path)
                self.footer_status.setText("Turbo %100 iptal komutu gönderildi.")
            else:
                send_daemon_command("turbo", {"duration_sec": 300}, command_path=cmd_path)
                self.footer_status.setText("Turbo %100 (5 dk) başlatıldı!")
        else:
            now = time.monotonic()
            if self._local_turbo_until > now:
                self._local_turbo_until = 0.0
                self.footer_status.setText("Turbo %100 iptal edildi.")
            else:
                self._local_turbo_until = now + 300.0
                self._dispatch_apply(MAX_DUTY, emergency=False, turbo=True, apply_rgb=False)
                self.footer_status.setText("Turbo %100 (5 dk) aktif!")

    def _on_settings_apply(self) -> None:
        self.settings_tab.write_to_config(self.config)
        self.config = self.config.sanitized()
        self.failsafe.trigger_temp_c = self.config.emergency_temp_c
        self.health_monitor.gpu_boost_temp_c = self.config.automation.gpu_boost_temp_c
        self.health_monitor.prewarn_liquid_temp_c = self.config.automation.prewarn_temp_c
        self._load_config_into_ui()
        self._save_and_apply_config(apply_rgb=False)

    def _on_test_notification(self) -> None:
        sound = self.config.automation.sound_alerts
        self.notifications.send_test(sound_enabled=sound)
        if self._tray is not None:
            self._tray.showMessage(
                "NZXT Control — Bildirim Testi",
                "Tepsi ve oyun içi kritik uyarı sistemi aktif!",
                QSystemTrayIcon.MessageIcon.Information,
                4000,
            )
        self.footer_status.setText("Test bildirimi gönderildi.")

    def _on_autostart_toggled(self, enabled: bool) -> None:
        set_autostart_enabled(enabled)
        self.footer_status.setText(
            "XDG Autostart etkinleştirildi (~/.config/autostart/nzxt-control.desktop)."
            if enabled
            else "XDG Autostart kapatıldı."
        )

    def _on_save_custom_profile(self, name: str) -> None:
        if not name:
            self.footer_status.setText("Özel profil için bir ad girin.")
            return
        self.config.save_named_profile(name)
        self._load_config_into_ui()
        self._save_and_apply_config(apply_rgb=False)
        self.footer_status.setText(f"Özel profil kaydedildi: {name}")

    def _on_load_custom_profile(self, name: str) -> None:
        if not name or name not in self.config.custom_profiles:
            return
        self.config.load_named_profile(name)
        self._load_config_into_ui()
        self._save_and_apply_config(apply_rgb=True)
        self.footer_status.setText(f"Özel profil yüklendi: {name}")

    def _on_delete_custom_profile(self, name: str) -> None:
        if name in self.config.custom_profiles:
            del self.config.custom_profiles[name]
            self._load_config_into_ui()
            self._save_and_apply_config(apply_rgb=False)
            self.footer_status.setText(f"Özel profil silindi: {name}")

    def _on_export_config(self) -> None:
        dest, _ = QFileDialog.getSaveFileName(
            self, "Yapılandırmayı Dışa Aktar", "nzxt-control-backup.json", "JSON (*.json)"
        )
        if dest:
            try:
                export_config_file(self.config, dest)
                self.footer_status.setText(f"Dışa aktarıldı: {dest}")
            except OSError as exc:
                self.footer_status.setText(f"Dışa aktarma hatası: {exc}")

    def _on_import_config(self) -> None:
        src, _ = QFileDialog.getOpenFileName(
            self, "Yapılandırmayı İçe Aktar", "", "JSON (*.json)"
        )
        if src:
            try:
                self.config = import_config_file(src)
                self._load_config_into_ui()
                self._save_and_apply_config(apply_rgb=True)
                self.footer_status.setText(f"İçe aktarıldı ve uygulandı: {src}")
            except (OSError, ValueError) as exc:
                self.footer_status.setText(f"İçe aktarma hatası: {exc}")

    def _on_reset_stats(self) -> None:
        self.health_monitor.reset_stats()
        self.footer_status.setText("Oturum istatistikleri sıfırlandı.")

    def _on_toggle_csv(self) -> None:
        if self.csv_recorder.active:
            p = self.csv_recorder.stop()
            self.insights_tab.set_csv_recording(False)
            self.footer_status.setText(f"CSV kaydı durduruldu: {p}")
        else:
            p = self.csv_recorder.start()
            self.insights_tab.set_csv_recording(True, str(p))
            self.footer_status.setText(f"CSV kaydı başladı: {p}")

    def _on_reinit_usb(self) -> None:
        cmd_path = resolve_command_path(self.state_path.parent if self.state_path else None)
        if self._daemon_state is not None and not self.mock_mode:
            send_daemon_command("reinit_usb", {}, command_path=cmd_path)
            self.footer_status.setText("USB yeniden başlatma komutu servise iletildi.")
        else:
            res = self.client.initialize_all()
            self.footer_status.setText(res.message)

    def _on_copy_support_bundle(self) -> None:
        bundle = generate_support_bundle(self.config_path, self.state_path, mock=self.mock_mode)
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(bundle)
        self.footer_status.setText("Tanılama raporu panoya kopyalandı (Markdown).")

    def _save_and_apply_config(self, apply_rgb: bool = False) -> None:
        stamp = time.strftime("%H:%M:%S")

        # Single-writer mode: when systemd daemon is active, write to the daemon's
        # exact config path and let the daemon handle all USB HID hardware writes.
        if self._daemon_state is not None and not self.mock_mode:
            target_cfg = Path(self._daemon_state.config_path) if self._daemon_state.config_path else self.config_path
            try:
                saved_path = save_config(self.config, target_cfg)
                signalled = signal_daemon_reload(self._daemon_state.daemon_pid)
                extra = " (anında SIGHUP iletildi)" if signalled else " (servis ~2sn içinde uygular)"
                self.footer_status.setText(f"[{stamp}] Kaydedildi: {saved_path}{extra}")
            except PermissionError:
                self._show_banner(
                    f"İzin Hatası: Arka plan servisinin kullandığı `{target_cfg}` dosyasına yazılamadı. "
                    "Kullanıcınızın `wheel` grubunda olduğundan ve `/etc/nzxt-control` yazma izinlerinden emin olun.",
                    level="error",
                )
                self.footer_status.setText(f"[{stamp}] Hata: {target_cfg} yazma izni yok")
            except OSError as exc:
                self.footer_status.setText(f"[{stamp}] Yapılandırma kaydedilemedi: {exc}")
            return

        # Direct fallback mode (daemon inactive or --mock mode)
        try:
            saved_path = save_config(self.config, self.config_path)
            self.footer_status.setText(f"[{stamp}] Kaydedildi: {saved_path}")
        except OSError as exc:
            self.footer_status.setText(f"[{stamp}] Yapılandırma kaydedilemedi: {exc}")

        _, fan_duty, emergency = compute_target_duties(
            liquid_temp_c=self._last_liquid_temp,
            pump_curve=self.config.pump_curve,
            fan_curve=self.config.fan_curve,
            failsafe_state=self.failsafe,
            cpu_temp_c=self._last_cpu_temp,
            pump_rpm=self._last_pump_rpm,
        )
        self._last_applied_fan_duty = fan_duty
        self._dispatch_apply(
            fan_duty=fan_duty,
            emergency=emergency,
            apply_rgb=apply_rgb,
        )

    def _dispatch_apply(
        self,
        fan_duty: int,
        emergency: bool = False,
        turbo: bool = False,
        apply_rgb: bool = False,
    ) -> None:
        if self._apply_worker is not None and self._apply_worker.isRunning():
            # Never silently drop an emergency 100% or latest user setting while a write is in flight!
            prev = self._pending_apply
            if prev is None or emergency or not prev[1]:
                self._pending_apply = (
                    fan_duty,
                    emergency,
                    turbo,
                    apply_rgb or (prev[3] if prev else False),
                )
            return

        self._apply_worker = ApplySettingsWorker(
            client=self.client,
            config=self.config,
            fan_duty=fan_duty,
            liquid_temp_c=self._last_liquid_temp,
            cpu_temp_c=self._last_cpu_temp,
            gpu_temp_c=self._last_gpu_temp,
            emergency=emergency,
            turbo=turbo,
            has_kraken_fan=self._last_has_kraken_fan,
            apply_rgb=apply_rgb,
            parent=self,
        )
        self._apply_worker.finished_apply.connect(self._on_apply_finished)
        self._apply_worker.start()

    def _on_apply_finished(self, ok: bool, message: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        if ok:
            self.footer_status.setText(f"[{stamp}] {message}")
        else:
            self.footer_status.setText(f"[{stamp}] Uyarı: {message}")
        if self._pending_apply is not None:
            fan_duty, emergency, turbo, apply_rgb = self._pending_apply
            self._pending_apply = None
            self._dispatch_apply(fan_duty, emergency=emergency, turbo=turbo, apply_rgb=apply_rgb)

    def _poll_telemetry(self) -> None:
        if self._telemetry_worker is not None and self._telemetry_worker.isRunning():
            return
        self._telemetry_worker = TelemetryWorker(
            self.client,
            use_daemon_state=not self.mock_mode,
            state_path=self.state_path,
            parent=self,
        )
        self._telemetry_worker.data_ready.connect(self._on_telemetry_ready)
        self._telemetry_worker.start()

    def _on_telemetry_ready(
        self,
        snapshot: HardwareSnapshot,
        sys_temps: SystemTemps,
        daemon_state: Optional[DaemonState],
    ) -> None:
        self._daemon_state = daemon_state
        liquid_temp = snapshot.kraken.liquid_temp_c if snapshot.kraken else None
        pump_rpm = snapshot.kraken.pump_rpm if snapshot.kraken else None
        self._last_liquid_temp = liquid_temp
        self._last_cpu_temp = sys_temps.cpu_temp_c
        self._last_gpu_temp = sys_temps.gpu_temp_c
        self._last_pump_rpm = pump_rpm
        self._last_has_kraken_fan = bool(snapshot.kraken and snapshot.kraken.has_direct_fan)
        self.curve_widget.set_current_liquid_temp(liquid_temp)
        self.fan_studio.update_live_snapshot(snapshot)
        self.rgb_studio.set_live_temps(liquid_temp, sys_temps.cpu_temp_c, sys_temps.gpu_temp_c)

        if daemon_state is not None:
            mode_tags = [f"PID {daemon_state.daemon_pid}"]
            if daemon_state.game_mode_active:
                mode_tags.append(f"Oyun: {daemon_state.active_game_name}")
            if daemon_state.night_mode_active:
                mode_tags.append("Gece Modu")
            self.footer_mode.setText(f"Mod: Arka Plan Servisi ({' • '.join(mode_tags)})")
            emergency = daemon_state.emergency_active
            pump_stalled = daemon_state.pump_stall_detected
            emergency_reason = daemon_state.emergency_reason
            kernel_warnings = daemon_state.kernel_driver_warnings
            turbo_rem = daemon_state.turbo_remaining_sec
            target_fan_for_hist = daemon_state.target_fan_duty
        else:
            self.footer_mode.setText(
                "Mod: Simülasyon" if self.mock_mode else "Mod: Doğrudan Kontrol (systemd servisi kapalı)"
            )
            turbo_rem = max(0, int(round(self._local_turbo_until - time.monotonic())))
            smoothed_liquid = self.temp_smoother.update(liquid_temp)
            _, target_fan_duty, emergency = compute_target_duties(
                liquid_temp_c=liquid_temp,
                pump_curve=self.config.pump_curve,
                fan_curve=self.config.fan_curve,
                failsafe_state=self.failsafe,
                cpu_temp_c=sys_temps.cpu_temp_c,
                pump_rpm=pump_rpm,
                smoothed_liquid_temp_c=smoothed_liquid,
            )
            target_fan_for_hist = MAX_DUTY if (emergency or turbo_rem > 0) else target_fan_duty
            pump_stalled = is_pump_stalled(pump_rpm)
            if pump_stalled:
                emergency_reason = "KRİTİK: Pompa 0 RPM (durmuş/bağlantı kopuk)!"
            elif emergency and liquid_temp is not None:
                emergency_reason = f"Sıvı sıcaklığı {liquid_temp:.1f}°C (>{self.failsafe.trigger_temp_c:.0f}°C)"
            elif emergency:
                emergency_reason = "Yedek CPU/Termal acil koruması aktif"
            else:
                emergency_reason = ""
            kernel_warnings = self._local_kernel_warnings

            # Direct fallback control ONLY when systemd daemon is NOT running
            if emergency:
                if not self._was_emergency or pump_stalled:
                    self._was_emergency = True
                    self._last_applied_fan_duty = MAX_DUTY
                    self._dispatch_apply(MAX_DUTY, emergency=True, apply_rgb=True)
                    self.local_events.add("CRITICAL", "failsafe", emergency_reason)
                self.notifications.send_critical(
                    "gui_pump_stall" if pump_stalled else "gui_overheat",
                    "KRİTİK: NZXT Pompa 0 RPM!" if pump_stalled else "ACİL: NZXT Sıvı Soğutma %100!",
                    f"{emergency_reason}. Tüm fanlar ve pompa %100 hızına çekildi.",
                    sound_enabled=self.config.automation.sound_alerts,
                )
            elif turbo_rem > 0:
                if self._last_applied_fan_duty != MAX_DUTY:
                    self._last_applied_fan_duty = MAX_DUTY
                    self._dispatch_apply(MAX_DUTY, emergency=False, turbo=True, apply_rgb=False)
            else:
                if self._was_emergency:
                    self._was_emergency = False
                    self._last_applied_fan_duty = None
                    self._dispatch_apply(target_fan_duty, emergency=False, apply_rgb=True)
                elif snapshot.smart_device is not None and should_apply_fan_duty(
                    self._last_applied_fan_duty, target_fan_duty, emergency=False
                ):
                    self._last_applied_fan_duty = target_fan_duty
                    self._dispatch_apply(target_fan_duty, emergency=False, apply_rgb=False)

        # Update Turbo button & tray Turbo label
        if turbo_rem > 0:
            self.turbo_btn.setText(f"Turbo Aktif ({turbo_rem}sn)")
            self.turbo_btn.setStyleSheet(
                "background-color: #2b2316; color: #e5a039; border: 1px solid #8a5e1e; "
                "border-radius: 5px; padding: 5px 11px; font-weight: 600;"
            )
            if self._tray_turbo_action is not None:
                self._tray_turbo_action.setText(f"Turbo İptal Et ({turbo_rem}sn)")
        else:
            self.turbo_btn.setText("Turbo %100")
            self.turbo_btn.setStyleSheet("")
            if self._tray_turbo_action is not None:
                self._tray_turbo_action.setText("Turbo %100 (5 dk)")

        # Update rolling history, session stats, health insights, and optional CSV recorder
        local_health = self.health_monitor.evaluate(
            snapshot, sys_temps, fan_duty_pct=target_fan_for_hist, kernel_warnings=kernel_warnings
        )
        self.csv_recorder.record(
            snapshot,
            sys_temps,
            profile=daemon_state.active_profile if daemon_state else self.config.active_profile,
            emergency=emergency,
        )
        self.insights_tab.update_insights(
            samples=list(self.health_monitor.history),
            monitor=self.health_monitor,
            sys_temps=sys_temps,
            score=daemon_state.health_score if daemon_state else local_health.score,
            status_label=daemon_state.health_status_label if daemon_state else local_health.status_label,
            issues=daemon_state.health_issues if daemon_state else local_health.issues,
            rate_c_per_min=daemon_state.liquid_rate_c_per_min if daemon_state else local_health.liquid_rate_c_per_min,
            daemon_started_at=daemon_state.daemon_started_at if daemon_state else 0.0,
            events=daemon_state.recent_events if daemon_state else [e.to_dict() for e in self.local_events.recent(30)],
        )
        self._mini_window.update_metrics(
            snapshot=snapshot,
            sys_temps=sys_temps,
            active_profile=daemon_state.active_profile if daemon_state else self.config.active_profile,
            emergency=emergency,
            turbo_rem=turbo_rem,
        )

        # Update top banner & status badge
        tray_state = "ok"
        if emergency:
            tray_state = "emergency"
            badge_txt = "POMPA 0 RPM!" if pump_stalled else "ACİL %100"
            self._set_badge(badge_txt, "emergency")
            self._show_banner(
                f"ACİL SOĞUTMA AKTİF: {emergency_reason} — Tüm fanlar ve pompa yüksek/tam hıza çekildi.",
                level="error",
            )
            now_m = time.monotonic()
            if self._tray is not None and (now_m - self._last_tray_alert_time) >= 60.0:
                self._last_tray_alert_time = now_m
                self._tray.showMessage(
                    "KRİTİK: NZXT Soğutma Uyarısı",
                    emergency_reason,
                    QSystemTrayIcon.MessageIcon.Critical,
                    8000,
                )
        elif snapshot.error:
            tray_state = "error"
            self._set_badge("CİHAZ HATASI", "error")
            self._show_banner(f"Donanım Hatası: {snapshot.error}", level="error")
        elif snapshot.warnings or kernel_warnings:
            tray_state = "warning"
            self._set_badge("UYARI", "warning")
            all_warns = list(snapshot.warnings) + list(kernel_warnings)
            self._show_banner("Uyarı: " + " | ".join(all_warns), level="warning")
        else:
            if liquid_temp is not None and liquid_temp >= 36.0:
                tray_state = "warm"
            self._set_badge("NORMAL", "ok")
            self.alert_banner.setVisible(False)

        # Sync active profile badge (including live GameMode / App Sync override)
        eff_profile = daemon_state.active_profile if daemon_state else self.config.active_profile
        eff_label = PROFILE_LABELS.get(eff_profile, eff_profile)
        if daemon_state and daemon_state.game_mode_active and daemon_state.active_game_name:
            self.active_profile_lbl.setText(f"Aktif: {eff_label} ({daemon_state.active_game_name})")
        elif daemon_state and daemon_state.night_mode_active:
            self.active_profile_lbl.setText(f"Aktif: {eff_label} (Gece)")
        else:
            self.active_profile_lbl.setText(f"Aktif: {eff_label}")

        # Update live system tray icon, menu status line & hover tooltip
        if self._tray is not None:
            icon = render_tray_icon(liquid_temp, tray_state)
            self._tray.setIcon(icon)
            self.setWindowIcon(icon)
            liq_txt = f"{liquid_temp:.1f}°C" if liquid_temp is not None else "N/A"
            rpm_txt = f"{pump_rpm} RPM" if pump_rpm is not None else "N/A"
            cpu_txt = f"{sys_temps.cpu_temp_c:.0f}°C" if sys_temps.cpu_temp_c is not None else "N/A"
            gpu_txt = f"{sys_temps.gpu_temp_c:.0f}°C" if sys_temps.gpu_temp_c is not None else "N/A"
            if self._tray_status_action is not None:
                self._tray_status_action.setText(
                    f"Sıvı: {liq_txt} | Pompa: {rpm_txt} | CPU: {cpu_txt} | GPU: {gpu_txt}"
                )
            self._tray.setToolTip(
                f"NZXT Control | Sıvı: {liq_txt} | Pompa: {rpm_txt} | CPU: {cpu_txt} | GPU: {gpu_txt} | Profil: {eff_label}"
            )

        # Update 2x2 live KPI tiles with dynamic thermal color & micro progress bars
        if liquid_temp is not None:
            self.liquid_temp_big.setText(f"{liquid_temp:.1f} °C")
            liq_pct = ((liquid_temp - 20.0) / 25.0) * 100.0
            if emergency:
                liq_col = "#e05252"
                self.liquid_state_lbl.setText("Acil %100 aktif")
            elif liquid_temp >= 36.0:
                liq_col = "#e5a039"
                self.liquid_state_lbl.setText("Yük altında")
            else:
                liq_col = "#4f8cff"
                self.liquid_state_lbl.setText("Normal")
            self.liquid_temp_big.setStyleSheet(f"color: {liq_col};")
            self._set_kpi_bar(self.liquid_kpi_bar, liq_pct, liq_col)
        else:
            self.liquid_temp_big.setText("-- °C")
            self.liquid_state_lbl.setText("Bağlı değil")
            self.liquid_temp_big.setStyleSheet("color: #7c8594;")
            self._set_kpi_bar(self.liquid_kpi_bar, 0, "#4f8cff")

        if snapshot.kraken is not None and snapshot.kraken.pump_rpm is not None:
            rpm = snapshot.kraken.pump_rpm
            self.pump_kpi_val.setText(f"{rpm} RPM")
            p_col = "#e05252" if rpm <= 0 else "#4f8cff"
            self.pump_kpi_val.setStyleSheet("color: #e05252;" if rpm <= 0 else "color: #f3f5f9;")
            duty_p = snapshot.kraken.pump_duty_pct
            self.pump_kpi_sub.setText(f"Görev %{duty_p}" if duty_p is not None else "Kraken")
            self._set_kpi_bar(self.pump_kpi_bar, float(duty_p or 0), p_col)
        else:
            self.pump_kpi_val.setText("-- RPM")
            self.pump_kpi_val.setStyleSheet("color: #7c8594;")
            self.pump_kpi_sub.setText("Bağlı değil")
            self._set_kpi_bar(self.pump_kpi_bar, 0, "#4f8cff")

        if sys_temps.cpu_temp_c is not None:
            ct = sys_temps.cpu_temp_c
            c_col = "#e05252" if ct >= 82.0 else ("#e5a039" if ct >= 68.0 else "#34c77b")
            self.cpu_kpi_val.setText(f"{ct:.1f} °C")
            self.cpu_kpi_val.setStyleSheet(f"color: {'#f3f5f9' if ct < 68.0 else c_col};")
            sub_parts = []
            if sys_temps.cpu_usage_pct is not None:
                sub_parts.append(f"%{sys_temps.cpu_usage_pct:.0f}")
            if sys_temps.cpu_freq_mhz is not None:
                sub_parts.append(f"{sys_temps.cpu_freq_mhz / 1000.0:.2f} GHz")
            self.cpu_kpi_sub.setText(" • ".join(sub_parts) if sub_parts else (sys_temps.cpu_source or "hwmon"))
            self._set_kpi_bar(self.cpu_kpi_bar, ((ct - 25.0) / 70.0) * 100.0, c_col)
        else:
            self.cpu_kpi_val.setText("-- °C")
            self.cpu_kpi_val.setStyleSheet("color: #7c8594;")
            self.cpu_kpi_sub.setText("Okunamadı")
            self._set_kpi_bar(self.cpu_kpi_bar, 0, "#34c77b")

        if sys_temps.gpu_temp_c is not None:
            gt = sys_temps.gpu_temp_c
            g_col = "#e05252" if gt >= 82.0 else ("#e5a039" if gt >= 68.0 else "#34c77b")
            self.gpu_kpi_val.setText(f"{gt:.1f} °C")
            self.gpu_kpi_val.setStyleSheet(f"color: {'#f3f5f9' if gt < 68.0 else g_col};")
            g_parts = []
            if sys_temps.gpu_usage_pct is not None:
                g_parts.append(f"%{sys_temps.gpu_usage_pct:.0f}")
            if sys_temps.gpu_power_w is not None:
                g_parts.append(f"{sys_temps.gpu_power_w:.0f} W")
            if not g_parts and sys_temps.gpu_name:
                g_parts.append(sys_temps.gpu_name[:22])
            self.gpu_kpi_sub.setText(" • ".join(g_parts) if g_parts else "GPU")
            self._set_kpi_bar(self.gpu_kpi_bar, ((gt - 25.0) / 65.0) * 100.0, g_col)
        else:
            self.gpu_kpi_val.setText("-- °C")
            self.gpu_kpi_val.setStyleSheet("color: #7c8594;")
            self.gpu_kpi_sub.setText("Algılanmadı")
            self._set_kpi_bar(self.gpu_kpi_bar, 0, "#34c77b")

        # Populate live telemetry table
        rows: List[Tuple[str, str, str]] = []

        if snapshot.kraken is not None:
            k = snapshot.kraken
            rows.append(
                (
                    "Sıvı Sıcaklığı",
                    f"{k.liquid_temp_c:.1f} °C" if k.liquid_temp_c is not None else "N/A",
                    "NZXT Kraken X",
                )
            )
            if k.pump_rpm is not None and k.pump_rpm <= 0:
                pump_val = "0 RPM (ARIZA!)"
            elif k.pump_rpm is not None:
                pump_val = f"{k.pump_rpm} RPM"
            else:
                pump_val = "N/A"
            pump_detail = f"Görev: %{k.pump_duty_pct}" if k.pump_duty_pct is not None else "Kraken Pompa"
            rows.append(("Pompa Hızı", pump_val, pump_detail))
            if k.has_direct_fan:
                f_val = f"{k.fan_rpm} RPM" if k.fan_rpm is not None else "N/A"
                f_det = f"Görev: %{k.fan_duty_pct}" if k.fan_duty_pct is not None else "Kraken Fan"
                rows.append(("Kraken Fan", f_val, f_det))
        else:
            rows.append(("Sıvı Sıcaklığı", "Bulunamadı", "Kraken X bağlı değil"))
            rows.append(("Pompa Hızı", "Bulunamadı", "Kraken X bağlı değil"))

        # CPU Temp
        cpu_val = f"{sys_temps.cpu_temp_c:.1f} °C" if sys_temps.cpu_temp_c is not None else "Okunamadı"
        cpu_src = sys_temps.cpu_source or "psutil / hwmon"
        rows.append(("CPU Sıcaklığı", cpu_val, cpu_src))

        # GPU Temp
        if sys_temps.gpu_temp_c is not None:
            gpu_val = f"{sys_temps.gpu_temp_c:.1f} °C"
            gpu_det = sys_temps.gpu_name or "nvidia-smi"
        else:
            gpu_val = "Yok / N/A"
            gpu_det = sys_temps.gpu_error or "nvidia-smi"
        rows.append(("GPU Sıcaklığı", gpu_val, gpu_det))

        # Smart Device V2 Fan Channels (with custom labels from Fan Studio)
        if snapshot.smart_device is not None and snapshot.smart_device.fans:
            for idx, fan in enumerate(snapshot.smart_device.fans):
                ch_key = SMART_FAN_CHANNELS[idx] if idx < len(SMART_FAN_CHANNELS) else None
                display_name = (
                    self.config.fan_channels[ch_key].label
                    if ch_key and ch_key in self.config.fan_channels
                    else f"Smart Device {fan.name}"
                )
                rpm_txt = f"{fan.rpm} RPM" if fan.rpm is not None else "N/A"
                det_parts = []
                if fan.duty_pct is not None:
                    det_parts.append(f"%{fan.duty_pct}")
                if fan.control_mode:
                    det_parts.append(fan.control_mode)
                det_txt = " • ".join(det_parts) if det_parts else "Smart Device V2"
                rows.append((display_name, rpm_txt, det_txt))
            if snapshot.smart_device.noise_db is not None:
                rows.append(("Kasa Sesi", f"{snapshot.smart_device.noise_db:.0f} dB", "Smart Device V2"))
        elif snapshot.smart_device is None:
            rows.append(("Smart Device V2", "Bulunamadı", "Cihaz algılanmadı"))

        self._render_table(rows)

        # Device footer
        found_desc = []
        if snapshot.kraken:
            found_desc.append(snapshot.kraken.description)
        if snapshot.smart_device:
            found_desc.append(snapshot.smart_device.description)
        stamp = time.strftime("%H:%M:%S")
        if found_desc:
            self.device_info_lbl.setText(f"Cihazlar: {' • '.join(found_desc)}  |  Son güncelleme: {stamp}")
        else:
            self.device_info_lbl.setText(f"Bağlı NZXT cihazı algılanamadı  |  Son deneme: {stamp}")

    def _render_table(self, rows: List[Tuple[str, str, str]]) -> None:
        self.telemetry_table.setRowCount(len(rows))
        for idx, (sensor, value, detail) in enumerate(rows):
            s_item = QTableWidgetItem(sensor)
            v_item = QTableWidgetItem(value)
            d_item = QTableWidgetItem(detail)
            v_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            if "ARIZA" in value:
                v_item.setForeground(QColor("#e05252"))
            d_item.setForeground(QColor("#7c8594"))
            self.telemetry_table.setItem(idx, 0, s_item)
            self.telemetry_table.setItem(idx, 1, v_item)
            self.telemetry_table.setItem(idx, 2, d_item)
            self.telemetry_table.setRowHeight(idx, 34)

    def _set_badge(self, text: str, state: str) -> None:
        colors = {
            "ok": ("#16261f", "#34c77b", "#224234"),
            "warning": ("#272014", "#e5a039", "#4a391c"),
            "error": ("#2a1618", "#e05252", "#4d2327"),
            "emergency": ("#8f2428", "#ffffff", "#b83237"),
        }
        bg, fg, bd = colors.get(state, ("#1c2028", "#cfd5df", "#2b313d"))
        self.status_badge.setText(text)
        self.status_badge.setStyleSheet(
            f"background-color: {bg}; color: {fg}; border: 1px solid {bd}; "
            "border-radius: 5px; padding: 5px 11px; font-weight: 600; font-size: 11px;"
        )

    def _show_banner(self, text: str, level: str = "warning") -> None:
        if level == "error":
            self.alert_banner.setStyleSheet(
                "background-color: #271517; color: #f0b4b6; border: 1px solid #59262a; "
                "border-radius: 6px; padding: 7px 11px; font-size: 12px; font-weight: 500;"
            )
        else:
            self.alert_banner.setStyleSheet(
                "background-color: #241e14; color: #e8cfa0; border: 1px solid #4d3d20; "
                "border-radius: 6px; padding: 7px 11px; font-size: 12px; font-weight: 500;"
            )
        self.alert_banner.setText(text)
        self.alert_banner.setVisible(True)

    def closeEvent(self, event: QCloseEvent) -> None:
        """Minimize cleanly to system tray if enabled; on real exit never lower hardware speeds."""
        if (
            not self._force_quit
            and self._tray is not None
            and self.minimize_to_tray_cb.isChecked()
        ):
            event.ignore()
            self.hide()
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                self._tray.showMessage(
                    "NZXT Control Tepside",
                    "Uygulama sistem tepsisine küçültüldü. Pompa ve fan koruması aktif.",
                    QSystemTrayIcon.MessageIcon.Information,
                    3000,
                )
            return

        self._timer.stop()
        self._mini_window.hide()
        if self._tray is not None:
            self._tray.hide()
        if self._telemetry_worker is not None and self._telemetry_worker.isRunning():
            self._telemetry_worker.wait(1500)
        if self._apply_worker is not None and self._apply_worker.isRunning():
            self._apply_worker.wait(1500)
        if self._calibrate_worker is not None and self._calibrate_worker.isRunning():
            self._calibrate_worker.wait(3000)
        event.accept()
        QApplication.quit()
