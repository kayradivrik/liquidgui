"""Detailed per-channel Fan (Smart Device V2) & Pump (Kraken X) studio widget."""

from __future__ import annotations

from typing import Dict, Optional

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..config import ControlConfig, FanChannelConfig, SMART_FAN_CHANNELS
from ..liquidctl_client import HardwareSnapshot
from ..safety import MAX_DUTY, MIN_FAN_DUTY, MIN_PUMP_DUTY


class _ChannelCard(QFrame):
    """Single Smart Device V2 fan channel control card (fan1, fan2, or fan3)."""

    changed = pyqtSignal()
    identify_requested = pyqtSignal(str)

    def __init__(self, channel_key: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.channel_key = channel_key
        self._suppress = False
        self.setObjectName("subCard")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 9, 10, 9)
        layout.setSpacing(7)

        # Row 1: Editable label + Identify button + live RPM readout
        top = QHBoxLayout()
        tag = QLabel(channel_key.upper())
        tag.setObjectName("channelTag")
        self.label_edit = QLineEdit()
        self.label_edit.setObjectName("inlineEdit")
        self.label_edit.setPlaceholderText(f"{channel_key.upper()} adı...")
        self.label_edit.textEdited.connect(lambda _t: self._emit_change())

        self.identify_btn = QPushButton("Tanı (5sn)")
        self.identify_btn.setObjectName("miniButton")
        self.identify_btn.setToolTip(
            f"Kasada hangi fanın {channel_key.upper()} olduğunu bulmak için 5 saniye %85 döndürür"
        )
        self.identify_btn.clicked.connect(lambda: self.identify_requested.emit(self.channel_key))

        self.rpm_label = QLabel("-- RPM  (--%)")
        self.rpm_label.setObjectName("rpmBadge")

        top.addWidget(tag)
        top.addWidget(self.label_edit, stretch=1)
        top.addWidget(self.identify_btn)
        top.addWidget(self.rpm_label)
        layout.addLayout(top)

        # Row 2: Live duty bar
        self.duty_bar = QProgressBar()
        self.duty_bar.setObjectName("dutyBar")
        self.duty_bar.setRange(0, 100)
        self.duty_bar.setValue(0)
        self.duty_bar.setTextVisible(False)
        self.duty_bar.setFixedHeight(6)
        layout.addWidget(self.duty_bar)

        # Row 3: Mode + Source selector + slider + spinbox
        ctrl = QHBoxLayout()
        ctrl.setSpacing(6)

        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Eğri (+Ofset)", "curve")
        self.mode_combo.addItem("Sabit (%)", "fixed")
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)

        self.source_combo = QComboBox()
        self.source_combo.addItem("Sıvı", "liquid")
        self.source_combo.addItem("GPU", "gpu")
        self.source_combo.addItem("CPU", "cpu")
        self.source_combo.setToolTip("Eğri modunda bu fan kanalının takip edeceği sıcaklık sensörü")
        self.source_combo.currentIndexChanged.connect(lambda _i: self._emit_change())

        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.spin = QSpinBox()
        self.slider.valueChanged.connect(self._on_slider_changed)
        self.spin.valueChanged.connect(self._on_spin_changed)

        ctrl.addWidget(self.mode_combo)
        ctrl.addWidget(self.source_combo)
        ctrl.addWidget(self.slider, stretch=1)
        ctrl.addWidget(self.spin)
        layout.addLayout(ctrl)

        self._apply_mode_ranges("curve")

    def _apply_mode_ranges(self, mode: str) -> None:
        self._suppress = True
        try:
            self.source_combo.setEnabled(mode == "curve")
            if mode == "fixed":
                self.slider.setRange(MIN_FAN_DUTY, MAX_DUTY)
                self.spin.setRange(MIN_FAN_DUTY, MAX_DUTY)
                self.spin.setPrefix("")
                self.spin.setSuffix(" %")
            else:
                self.slider.setRange(-25, 35)
                self.spin.setRange(-25, 35)
                self.spin.setPrefix("+")
                self.spin.setSuffix(" %")
        finally:
            self._suppress = False

    def _update_offset_prefix(self, val: int) -> None:
        if self.mode_combo.currentData() == "curve":
            self.spin.setPrefix("+" if val > 0 else "")

    def _on_mode_changed(self) -> None:
        if self._suppress:
            return
        mode = str(self.mode_combo.currentData())
        self._apply_mode_ranges(mode)
        default_val = 50 if mode == "fixed" else 0
        self._suppress = True
        self.slider.setValue(default_val)
        self.spin.setValue(default_val)
        self._update_offset_prefix(default_val)
        self._suppress = False
        self._emit_change()

    def _on_slider_changed(self, value: int) -> None:
        if self._suppress:
            return
        self._suppress = True
        self.spin.setValue(value)
        self._update_offset_prefix(value)
        self._suppress = False
        self._emit_change()

    def _on_spin_changed(self, value: int) -> None:
        if self._suppress:
            return
        self._suppress = True
        self.slider.setValue(value)
        self._update_offset_prefix(value)
        self._suppress = False
        self._emit_change()

    def _emit_change(self) -> None:
        if not self._suppress:
            self.changed.emit()

    def load_config(self, cfg: FanChannelConfig) -> None:
        self._suppress = True
        try:
            self.label_edit.setText(cfg.label)
            idx = self.mode_combo.findData(cfg.mode)
            self.mode_combo.setCurrentIndex(max(0, idx))
            src_idx = self.source_combo.findData(cfg.temp_source)
            self.source_combo.setCurrentIndex(max(0, src_idx))
            self._apply_mode_ranges(cfg.mode)
            val = cfg.fixed_duty if cfg.mode == "fixed" else cfg.offset_pct
            self.slider.setValue(val)
            self.spin.setValue(val)
            self._update_offset_prefix(val)
        finally:
            self._suppress = False

    def to_config(self) -> FanChannelConfig:
        mode = str(self.mode_combo.currentData())
        src = str(self.source_combo.currentData())
        val = self.spin.value()
        return FanChannelConfig(
            label=self.label_edit.text().strip() or self.channel_key.upper(),
            mode=mode,
            temp_source=src,
            fixed_duty=val if mode == "fixed" else 50,
            offset_pct=val if mode == "curve" else 0,
        ).sanitized(self.channel_key.upper())

    def update_live(self, rpm: Optional[int], duty: Optional[int], control_mode: str = "") -> None:
        rpm_txt = f"{rpm} RPM" if rpm is not None else "-- RPM"
        duty_txt = f"%{duty}" if duty is not None else "--%"
        mode_txt = f" • {control_mode}" if control_mode else ""
        self.rpm_label.setText(f"{rpm_txt}  ({duty_txt}{mode_txt})")
        self.duty_bar.setValue(max(0, min(100, duty or 0)))


class FanStudioWidget(QWidget):
    """Detailed Pump & Smart Device V2 per-channel Fan Studio."""

    apply_requested = pyqtSignal()
    identify_requested = pyqtSignal(str)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._suppress = False
        self._cards: Dict[str, _ChannelCard] = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 6, 0, 0)
        outer.setSpacing(10)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(2, 2, 4, 2)
        layout.setSpacing(10)

        # --- Pump Control Card ---
        pump_card = QFrame()
        pump_card.setObjectName("subCard")
        p_layout = QVBoxLayout(pump_card)
        p_layout.setContentsMargins(10, 9, 10, 9)
        p_layout.setSpacing(8)

        p_top = QHBoxLayout()
        p_title = QLabel("NZXT Kraken X — Pompa Kontrolü")
        p_title.setObjectName("subSectionTitle")
        self.pump_rpm_lbl = QLabel("-- RPM  (--%)")
        self.pump_rpm_lbl.setObjectName("rpmBadge")
        p_top.addWidget(p_title)
        p_top.addStretch()
        p_top.addWidget(self.pump_rpm_lbl)
        p_layout.addLayout(p_top)

        self.pump_bar = QProgressBar()
        self.pump_bar.setObjectName("pumpBar")
        self.pump_bar.setRange(0, 100)
        self.pump_bar.setTextVisible(False)
        self.pump_bar.setFixedHeight(6)
        p_layout.addWidget(self.pump_bar)

        p_ctrl = QHBoxLayout()
        p_ctrl.setSpacing(8)
        self.pump_mode_combo = QComboBox()
        self.pump_mode_combo.addItem("Sıvı Eğrisi (Donanım — Önerilen)", "curve")
        self.pump_mode_combo.addItem("Sabit Hız (Min %40)", "fixed")
        self.pump_mode_combo.currentIndexChanged.connect(self._on_pump_mode_changed)

        self.pump_slider = QSlider(Qt.Orientation.Horizontal)
        self.pump_slider.setRange(MIN_PUMP_DUTY, MAX_DUTY)
        self.pump_spin = QSpinBox()
        self.pump_spin.setRange(MIN_PUMP_DUTY, MAX_DUTY)
        self.pump_spin.setSuffix(" %")
        self.pump_slider.valueChanged.connect(self._on_pump_slider)
        self.pump_spin.valueChanged.connect(self._on_pump_spin)

        p_ctrl.addWidget(self.pump_mode_combo)
        p_ctrl.addWidget(self.pump_slider, stretch=1)
        p_ctrl.addWidget(self.pump_spin)
        p_layout.addLayout(p_ctrl)
        layout.addWidget(pump_card)

        # --- Smart Device V2 Per-Channel Toggle ---
        smart_hdr = QHBoxLayout()
        s_title = QLabel("NZXT Smart Device V2 — Fan Kanalları (Min %30)")
        s_title.setObjectName("subSectionTitle")
        self.per_channel_cb = QCheckBox("Bağımsız Kanal Kontrolü (Fan 1/2/3)")
        self.per_channel_cb.setObjectName("trayCheckBox")
        self.per_channel_cb.toggled.connect(self._on_per_channel_toggled)
        smart_hdr.addWidget(s_title)
        smart_hdr.addStretch()
        smart_hdr.addWidget(self.per_channel_cb)
        layout.addLayout(smart_hdr)

        self.sync_hint = QLabel(
            "Senkronize mod aktif: Tüm Smart Device V2 fanları Eğri sekmesindeki sıvı eğrisini ortak takip eder."
        )
        self.sync_hint.setObjectName("mutedLabel")
        self.sync_hint.setWordWrap(True)
        layout.addWidget(self.sync_hint)

        # Per-channel cards container
        self.channels_container = QWidget()
        c_layout = QVBoxLayout(self.channels_container)
        c_layout.setContentsMargins(0, 0, 0, 0)
        c_layout.setSpacing(8)
        for ch in SMART_FAN_CHANNELS:
            card = _ChannelCard(ch)
            card.identify_requested.connect(self.identify_requested.emit)
            self._cards[ch] = card
            c_layout.addWidget(card)
        layout.addWidget(self.channels_container)
        layout.addStretch()

        scroll.setWidget(content)
        outer.addWidget(scroll, stretch=1)

        # Apply button
        self.apply_btn = QPushButton("Fan ve Pompa Ayarlarını Uygula ve Kaydet")
        self.apply_btn.setObjectName("primaryButton")
        self.apply_btn.clicked.connect(self.apply_requested.emit)
        outer.addWidget(self.apply_btn)

    def _on_pump_mode_changed(self) -> None:
        is_fixed = self.pump_mode_combo.currentData() == "fixed"
        self.pump_slider.setEnabled(is_fixed)
        self.pump_spin.setEnabled(is_fixed)

    def _on_pump_slider(self, val: int) -> None:
        if not self._suppress:
            self._suppress = True
            self.pump_spin.setValue(val)
            self._suppress = False

    def _on_pump_spin(self, val: int) -> None:
        if not self._suppress:
            self._suppress = True
            self.pump_slider.setValue(val)
            self._suppress = False

    def _on_per_channel_toggled(self, checked: bool) -> None:
        self.sync_hint.setVisible(not checked)
        # Keep Identify buttons clickable even in sync mode so users can locate physical fans!
        for card in self._cards.values():
            card.label_edit.setEnabled(checked)
            card.mode_combo.setEnabled(checked)
            card.source_combo.setEnabled(checked and card.mode_combo.currentData() == "curve")
            card.slider.setEnabled(checked)
            card.spin.setEnabled(checked)

    def load_from_config(self, cfg: ControlConfig) -> None:
        self._suppress = True
        try:
            idx = self.pump_mode_combo.findData(cfg.pump_mode)
            self.pump_mode_combo.setCurrentIndex(max(0, idx))
            self.pump_slider.setValue(cfg.pump_fixed_duty)
            self.pump_spin.setValue(cfg.pump_fixed_duty)
            self._on_pump_mode_changed()

            self.per_channel_cb.setChecked(cfg.smart_device_per_channel)
            self._on_per_channel_toggled(cfg.smart_device_per_channel)

            for ch in SMART_FAN_CHANNELS:
                self._cards[ch].load_config(cfg.fan_channels[ch])
        finally:
            self._suppress = False

    def write_to_config(self, cfg: ControlConfig) -> None:
        cfg.pump_mode = str(self.pump_mode_combo.currentData())
        cfg.pump_fixed_duty = self.pump_spin.value()
        cfg.smart_device_per_channel = self.per_channel_cb.isChecked()
        for ch in SMART_FAN_CHANNELS:
            cfg.fan_channels[ch] = self._cards[ch].to_config()

    def update_live_snapshot(self, snapshot: HardwareSnapshot) -> None:
        if snapshot.kraken is not None:
            k = snapshot.kraken
            rpm_t = f"{k.pump_rpm} RPM" if k.pump_rpm is not None else "-- RPM"
            duty_t = f"%{k.pump_duty_pct}" if k.pump_duty_pct is not None else "--%"
            self.pump_rpm_lbl.setText(f"{rpm_t}  ({duty_t})")
            self.pump_bar.setValue(max(0, min(100, k.pump_duty_pct or 0)))

        if snapshot.smart_device is not None:
            for idx, ch in enumerate(SMART_FAN_CHANNELS):
                if idx < len(snapshot.smart_device.fans):
                    fan = snapshot.smart_device.fans[idx]
                    self._cards[ch].update_live(fan.rpm, fan.duty_pct, fan.control_mode)
                else:
                    self._cards[ch].update_live(None, None)
