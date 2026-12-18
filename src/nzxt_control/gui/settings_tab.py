"""Automation & Power-User Settings tab (GameMode, Night Schedule, Alerts, Autostart, Profiles, Backup)."""

from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..autostart import is_autostart_enabled
from ..config import AppSyncRule, BUILTIN_PROFILES, ControlConfig, PROFILE_LABELS
from ..rgb import RGB_PRESETS


class SettingsTabWidget(QWidget):
    """Tab 5: GameMode, Night Schedule, Gaming Alerts/Sound, Autostart, Custom Profiles & Backup."""

    apply_settings_requested = pyqtSignal()
    test_notification_requested = pyqtSignal()
    autostart_toggled = pyqtSignal(bool)
    save_custom_profile_requested = pyqtSignal(str)
    load_custom_profile_requested = pyqtSignal(str)
    delete_custom_profile_requested = pyqtSignal(str)
    export_config_requested = pyqtSignal()
    import_config_requested = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._suppress = False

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

        # --- 1. GameMode Card ---
        game_card = QFrame()
        game_card.setObjectName("subCard")
        g_layout = QVBoxLayout(game_card)
        g_layout.setContentsMargins(10, 9, 10, 9)
        g_layout.setSpacing(6)

        g_top = QHBoxLayout()
        self.game_mode_cb = QCheckBox("Otomatik Oyun Modu (Oyun algılanınca soğutmayı yükselt)")
        self.game_mode_cb.setObjectName("trayCheckBox")
        self.game_profile_combo = QComboBox()
        for k in BUILTIN_PROFILES:
            self.game_profile_combo.addItem(PROFILE_LABELS[k], k)
        g_top.addWidget(self.game_mode_cb, stretch=1)
        g_top.addWidget(self.game_profile_combo)
        g_layout.addLayout(g_top)

        g_lbl = QLabel("İzlenen Oyun Süreçleri (virgülle ayır — Steam/Proton/Lutris/gamescope dahil):")
        g_lbl.setObjectName("mutedLabel")
        self.game_procs_edit = QLineEdit()
        self.game_procs_edit.setObjectName("inlineEdit")
        g_layout.addWidget(g_lbl)
        g_layout.addWidget(self.game_procs_edit)
        layout.addWidget(game_card)

        # --- 1b. App Sync (Per-Application Cooling + RGB Rules) ---
        self._app_rules: list[AppSyncRule] = []
        app_card = QFrame()
        app_card.setObjectName("subCard")
        ap_layout = QVBoxLayout(app_card)
        ap_layout.setContentsMargins(10, 9, 10, 9)
        ap_layout.setSpacing(6)

        ap_title = QLabel("Uygulama Bazlı Profiller (App Sync)")
        ap_title.setObjectName("subSectionTitle")
        ap_layout.addWidget(ap_title)

        self.app_rule_list = QListWidget()
        self.app_rule_list.setObjectName("eventList")
        self.app_rule_list.setFixedHeight(78)
        ap_layout.addWidget(self.app_rule_list)

        ap_row = QHBoxLayout()
        ap_row.setSpacing(6)
        self.app_proc_edit = QLineEdit()
        self.app_proc_edit.setPlaceholderText("Süreç (ör. cs2, blender)")

        self.app_cool_combo = QComboBox()
        for k in BUILTIN_PROFILES:
            self.app_cool_combo.addItem(PROFILE_LABELS[k], k)

        self.app_rgb_combo = QComboBox()
        self.app_rgb_combo.addItem("RGB: Değişmesin", "")
        for pkey, (plabel, _pcfg) in RGB_PRESETS.items():
            self.app_rgb_combo.addItem(f"RGB: {plabel}", pkey)

        add_rule_btn = QPushButton("Ekle")
        add_rule_btn.setObjectName("miniButton")
        add_rule_btn.clicked.connect(self._on_add_app_rule)
        del_rule_btn = QPushButton("Sil")
        del_rule_btn.setObjectName("miniButton")
        del_rule_btn.clicked.connect(self._on_delete_app_rule)

        ap_row.addWidget(self.app_proc_edit, stretch=1)
        ap_row.addWidget(self.app_cool_combo)
        ap_row.addWidget(self.app_rgb_combo)
        ap_row.addWidget(add_rule_btn)
        ap_row.addWidget(del_rule_btn)
        ap_layout.addLayout(ap_row)
        layout.addWidget(app_card)

        # --- 2. Night Schedule Card ---
        night_card = QFrame()
        night_card.setObjectName("subCard")
        n_layout = QVBoxLayout(night_card)
        n_layout.setContentsMargins(10, 9, 10, 9)
        n_layout.setSpacing(6)

        n_top = QHBoxLayout()
        self.night_mode_cb = QCheckBox("Gece Modu Zamanlayıcısı")
        self.night_mode_cb.setObjectName("trayCheckBox")
        self.night_start_spin = QSpinBox()
        self.night_start_spin.setRange(0, 23)
        self.night_start_spin.setSuffix(":00")
        self.night_end_spin = QSpinBox()
        self.night_end_spin.setRange(0, 23)
        self.night_end_spin.setSuffix(":00")
        n_top.addWidget(self.night_mode_cb, stretch=1)
        n_top.addWidget(QLabel("Başlangıç:"))
        n_top.addWidget(self.night_start_spin)
        n_top.addWidget(QLabel("Bitiş:"))
        n_top.addWidget(self.night_end_spin)
        n_layout.addLayout(n_top)

        n_opts = QHBoxLayout()
        self.night_silent_cb = QCheckBox("Sessiz Profile Geç")
        self.night_silent_cb.setObjectName("trayCheckBox")
        self.night_off_rgb_cb = QCheckBox("RGB'leri Tamamen Kapat")
        self.night_off_rgb_cb.setObjectName("trayCheckBox")
        n_opts.addWidget(self.night_silent_cb)
        n_opts.addWidget(self.night_off_rgb_cb)
        n_opts.addStretch()
        n_layout.addLayout(n_opts)

        n_dim = QHBoxLayout()
        n_dim.addWidget(QLabel("Gece RGB Parlaklığı:"))
        self.night_dim_slider = QSlider(Qt.Orientation.Horizontal)
        self.night_dim_slider.setRange(10, 100)
        self.night_dim_lbl = QLabel("%25")
        self.night_dim_slider.valueChanged.connect(lambda v: self.night_dim_lbl.setText(f"%{v}"))
        n_dim.addWidget(self.night_dim_slider, stretch=1)
        n_dim.addWidget(self.night_dim_lbl)
        n_layout.addLayout(n_dim)
        layout.addWidget(night_card)

        # --- 3. Gaming Alerts, Sound, Safety Thresholds & Autostart ---
        alert_card = QFrame()
        alert_card.setObjectName("subCard")
        a_grid = QGridLayout(alert_card)
        a_grid.setContentsMargins(10, 9, 10, 9)
        a_grid.setSpacing(6)

        self.smart_dnd_cb = QCheckBox("Akıllı Oyun DND (Sadece kritik acil uyarıları göster)")
        self.smart_dnd_cb.setObjectName("trayCheckBox")
        self.sound_alert_cb = QCheckBox("Acil Durumda Sesli Alarm Çal")
        self.sound_alert_cb.setObjectName("trayCheckBox")
        self.autostart_cb = QCheckBox("Arch Oturum Açılışında Tepside Başlat (XDG Autostart)")
        self.autostart_cb.setObjectName("trayCheckBox")
        self.autostart_cb.setChecked(is_autostart_enabled())
        self.autostart_cb.toggled.connect(self._on_autostart_toggled)

        self.test_notif_btn = QPushButton("Test Bildirimi Gönder")
        self.test_notif_btn.setObjectName("miniButton")
        self.test_notif_btn.clicked.connect(self.test_notification_requested.emit)

        a_grid.addWidget(self.smart_dnd_cb, 0, 0, 1, 2)
        a_grid.addWidget(self.sound_alert_cb, 1, 0)
        a_grid.addWidget(self.test_notif_btn, 1, 1)
        a_grid.addWidget(self.autostart_cb, 2, 0, 1, 2)

        # Threshold spinboxes (hard ceiling 40.0°C; pre-warning strictly below emergency)
        self.prewarn_spin = QDoubleSpinBox()
        self.prewarn_spin.setRange(32.0, 38.5)
        self.prewarn_spin.setSingleStep(0.5)
        self.prewarn_spin.setSuffix(" °C")

        self.emerg_spin = QDoubleSpinBox()
        self.emerg_spin.setRange(36.0, 40.0)
        self.emerg_spin.setSingleStep(0.5)
        self.emerg_spin.setSuffix(" °C")
        self.emerg_spin.valueChanged.connect(self._on_emerg_temp_changed)

        self.gpu_boost_spin = QDoubleSpinBox()
        self.gpu_boost_spin.setRange(70.0, 95.0)
        self.gpu_boost_spin.setSingleStep(1.0)
        self.gpu_boost_spin.setSuffix(" °C")

        thr_row = QHBoxLayout()
        thr_row.addWidget(QLabel("Ön Uyarı:"))
        thr_row.addWidget(self.prewarn_spin)
        thr_row.addWidget(QLabel("Acil %100:"))
        thr_row.addWidget(self.emerg_spin)
        thr_row.addWidget(QLabel("GPU Fan Eşiği:"))
        thr_row.addWidget(self.gpu_boost_spin)
        a_grid.addLayout(thr_row, 3, 0, 1, 2)
        layout.addWidget(alert_card)

        # --- 4. Custom Named Profiles & Export/Import ---
        prof_card = QFrame()
        prof_card.setObjectName("subCard")
        p_layout = QVBoxLayout(prof_card)
        p_layout.setContentsMargins(10, 9, 10, 9)
        p_layout.setSpacing(6)

        p_title = QLabel("Özel Kullanıcı Profilleri ve Yedekleme")
        p_title.setObjectName("subSectionTitle")
        p_layout.addWidget(p_title)

        save_row = QHBoxLayout()
        self.custom_name_edit = QLineEdit()
        self.custom_name_edit.setObjectName("inlineEdit")
        self.custom_name_edit.setPlaceholderText("Yeni profil adı (ör. Gece Yayın, Yaz Sıcak)...")
        save_prof_btn = QPushButton("Mevcut Ayarı Kaydet")
        save_prof_btn.setObjectName("miniButton")
        save_prof_btn.clicked.connect(
            lambda: self.save_custom_profile_requested.emit(self.custom_name_edit.text().strip())
        )
        save_row.addWidget(self.custom_name_edit, stretch=1)
        save_row.addWidget(save_prof_btn)
        p_layout.addLayout(save_row)

        load_row = QHBoxLayout()
        self.custom_prof_combo = QComboBox()
        load_btn = QPushButton("Yükle")
        load_btn.setObjectName("miniButton")
        load_btn.clicked.connect(
            lambda: self.load_custom_profile_requested.emit(self.custom_prof_combo.currentText())
        )
        del_btn = QPushButton("Sil")
        del_btn.setObjectName("miniButton")
        del_btn.clicked.connect(
            lambda: self.delete_custom_profile_requested.emit(self.custom_prof_combo.currentText())
        )
        load_row.addWidget(self.custom_prof_combo, stretch=1)
        load_row.addWidget(load_btn)
        load_row.addWidget(del_btn)
        p_layout.addLayout(load_row)

        io_row = QHBoxLayout()
        export_btn = QPushButton("Ayarları Dışa Aktar (JSON)")
        export_btn.setObjectName("secondaryButton")
        export_btn.clicked.connect(self.export_config_requested.emit)
        import_btn = QPushButton("Ayarları İçe Aktar (JSON)")
        import_btn.setObjectName("secondaryButton")
        import_btn.clicked.connect(self.import_config_requested.emit)
        io_row.addWidget(export_btn)
        io_row.addWidget(import_btn)
        p_layout.addLayout(io_row)
        layout.addWidget(prof_card)

        layout.addStretch()
        scroll.setWidget(content)
        outer.addWidget(scroll, stretch=1)

        # Save Automation & Thresholds button
        self.apply_btn = QPushButton("Otomasyon ve Güvenlik Ayarlarını Kaydet")
        self.apply_btn.setObjectName("primaryButton")
        self.apply_btn.clicked.connect(self.apply_settings_requested.emit)
        outer.addWidget(self.apply_btn)

    def _on_emerg_temp_changed(self, value: float) -> None:
        max_prewarn = round(max(32.0, value - 1.5), 1)
        self.prewarn_spin.setMaximum(max_prewarn)
        if self.prewarn_spin.value() > max_prewarn:
            self.prewarn_spin.setValue(max_prewarn)

    def _on_autostart_toggled(self, checked: bool) -> None:
        if not self._suppress:
            self.autostart_toggled.emit(checked)

    def _refresh_app_rule_list(self) -> None:
        self.app_rule_list.clear()
        for r in self._app_rules:
            cool_lbl = PROFILE_LABELS.get(r.cooling_profile, r.cooling_profile)
            rgb_lbl = RGB_PRESETS[r.rgb_preset][0] if r.rgb_preset in RGB_PRESETS else "Değişmesin"
            self.app_rule_list.addItem(f"{r.process_name}  →  Soğutma: {cool_lbl}  |  RGB: {rgb_lbl}")

    def _on_add_app_rule(self) -> None:
        proc = self.app_proc_edit.text().strip().lower()
        if not proc:
            return
        rule = AppSyncRule(
            process_name=proc,
            cooling_profile=str(self.app_cool_combo.currentData()),
            rgb_preset=str(self.app_rgb_combo.currentData()),
        ).sanitized()
        # Replace if rule for same process already exists
        self._app_rules = [r for r in self._app_rules if r.process_name != rule.process_name]
        self._app_rules.append(rule)
        self.app_proc_edit.clear()
        self._refresh_app_rule_list()

    def _on_delete_app_rule(self) -> None:
        row = self.app_rule_list.currentRow()
        if 0 <= row < len(self._app_rules):
            self._app_rules.pop(row)
            self._refresh_app_rule_list()

    def load_from_config(self, cfg: ControlConfig) -> None:
        self._suppress = True
        try:
            a = cfg.automation
            self.game_mode_cb.setChecked(a.game_mode_enabled)
            idx = self.game_profile_combo.findData(a.game_profile)
            self.game_profile_combo.setCurrentIndex(max(0, idx))
            self.game_procs_edit.setText(", ".join(a.game_processes))

            # Sync cooling profile dropdown (built-in + custom named profiles)
            self.app_cool_combo.clear()
            for k in BUILTIN_PROFILES:
                self.app_cool_combo.addItem(PROFILE_LABELS[k], k)
            for cname in sorted(cfg.custom_profiles.keys()):
                self.app_cool_combo.addItem(f"Özel: {cname}", cname)
            self._app_rules = [r.sanitized() for r in a.app_sync_rules]
            self._refresh_app_rule_list()

            self.night_mode_cb.setChecked(a.night_mode_enabled)
            self.night_start_spin.setValue(a.night_start_hour)
            self.night_end_spin.setValue(a.night_end_hour)
            self.night_silent_cb.setChecked(a.night_use_silent_profile)
            self.night_off_rgb_cb.setChecked(a.night_turn_off_rgb)
            self.night_dim_slider.setValue(a.night_dim_rgb_pct)
            self.night_dim_lbl.setText(f"%{a.night_dim_rgb_pct}")

            self.smart_dnd_cb.setChecked(a.smart_dnd)
            self.sound_alert_cb.setChecked(a.sound_alerts)
            self.prewarn_spin.setValue(a.prewarn_temp_c)
            self.emerg_spin.setValue(cfg.emergency_temp_c)
            self.gpu_boost_spin.setValue(a.gpu_boost_temp_c)
            self.autostart_cb.setChecked(is_autostart_enabled())

            self.custom_prof_combo.clear()
            for name in sorted(cfg.custom_profiles.keys()):
                self.custom_prof_combo.addItem(name)
        finally:
            self._suppress = False

    def write_to_config(self, cfg: ControlConfig) -> None:
        a = cfg.automation
        a.game_mode_enabled = self.game_mode_cb.isChecked()
        a.game_profile = str(self.game_profile_combo.currentData())
        a.game_processes = [
            p.strip().lower() for p in self.game_procs_edit.text().split(",") if p.strip()
        ]
        a.app_sync_rules = [r.sanitized() for r in self._app_rules]
        a.night_mode_enabled = self.night_mode_cb.isChecked()
        a.night_start_hour = self.night_start_spin.value()
        a.night_end_hour = self.night_end_spin.value()
        a.night_use_silent_profile = self.night_silent_cb.isChecked()
        a.night_turn_off_rgb = self.night_off_rgb_cb.isChecked()
        a.night_dim_rgb_pct = self.night_dim_slider.value()
        a.smart_dnd = self.smart_dnd_cb.isChecked()
        a.sound_alerts = self.sound_alert_cb.isChecked()
        a.prewarn_temp_c = self.prewarn_spin.value()
        a.gpu_boost_temp_c = self.gpu_boost_spin.value()
        cfg.emergency_temp_c = self.emerg_spin.value()
