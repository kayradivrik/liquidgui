"""Detailed RGB & Lighting Studio widget with live animated Kraken & LED strip preview."""

from __future__ import annotations

import copy
import math
from typing import Dict, List, Optional

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QConicalGradient, QFont, QLinearGradient, QPainter, QPen
from PyQt6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from ..rgb import (
    KRAKEN_ONLY_MODES,
    RGB_DIRECTIONS,
    RGB_MODES,
    RGB_MODE_MAP,
    RGB_PRESETS,
    RGB_SPEEDS,
    RgbChannelConfig,
    RgbLightingConfig,
    liquid_temp_to_hex_color,
    normalize_hex_color,
    scale_hex_brightness,
)

QUICK_SWATCHES = (
    "00d4ff",  # Ice Cyan
    "3b82f6",  # Electric Blue
    "7c3aed",  # Violet
    "ec4899",  # Neon Pink
    "ef4444",  # Crimson Red
    "f97316",  # Solar Orange
    "10b981",  # Emerald
    "ffffff",  # Pure White
)


def _preview_colors_for_channel(
    ch: RgbChannelConfig,
    liquid_temp_c: Optional[float],
    enabled: bool,
) -> List[QColor]:
    if not enabled or ch.mode == "off":
        return [QColor("#1e293b")]
    if ch.mode == "liquid-temp":
        return [QColor("#" + liquid_temp_to_hex_color(liquid_temp_c, ch.brightness))]
    if ch.mode in ("spectrum-wave", "rainbow-flow", "super-rainbow", "rainbow-pulse"):
        rainbow = ["ff0055", "f97316", "eab308", "10b981", "00d4ff", "6366f1", "a855f7"]
        return [QColor("#" + scale_hex_brightness(c, ch.brightness)) for c in rainbow]
    scaled = ch.scaled_colors()
    if not scaled:
        return [QColor("#00d4ff")]
    return [QColor("#" + c) for c in scaled]


class RgbPreviewWidget(QWidget):
    """Live animated preview showing Kraken Infinity Mirror Ring+Logo and Smart Device V2 LED 1/2."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._rgb = RgbLightingConfig()
        self._liquid_temp: Optional[float] = 32.0
        self._phase: float = 0.0
        self.setMinimumHeight(138)
        self.setMaximumHeight(150)

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(80)
        self._anim_timer.timeout.connect(self._tick_anim)
        self._anim_timer.start()

    def set_state(self, rgb: RgbLightingConfig, liquid_temp: Optional[float]) -> None:
        self._rgb = copy.deepcopy(rgb.sanitized())
        self._liquid_temp = liquid_temp
        self.update()

    def _tick_anim(self) -> None:
        if not self.isVisible():
            return
        self._phase = (self._phase + 0.07) % (2.0 * math.pi)
        self.update()

    def paintEvent(self, _event: object) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = self.rect()
        painter.setPen(QPen(QColor("#222730"), 1))
        painter.setBrush(QBrush(QColor("#13161b")))
        painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 6, 6)

        enabled = self._rgb.enabled
        ring_cfg = self._rgb.kraken_ring
        logo_cfg = self._rgb.kraken_ring if self._rgb.kraken_sync else self._rgb.kraken_logo
        led1_cfg = self._rgb.smart_led1
        led2_cfg = self._rgb.smart_led1 if self._rgb.smart_sync else self._rgb.smart_led2

        # --- Left side: Kraken X Infinity Mirror Ring + NZXT Logo ---
        cx = 76.0
        cy = rect.height() / 2.0 + 4.0
        radius = 42.0

        # Outer dark pump cap
        painter.setBrush(QBrush(QColor("#0d0f13")))
        painter.setPen(QPen(QColor("#262b35"), 1.5))
        painter.drawEllipse(QPointF(cx, cy), radius + 7, radius + 7)

        ring_colors = _preview_colors_for_channel(ring_cfg, self._liquid_temp, enabled)
        pulse_alpha = 1.0
        if enabled and ring_cfg.mode in ("breathing", "super-breathing", "pulse", "rainbow-pulse"):
            pulse_alpha = 0.45 + 0.55 * (0.5 + 0.5 * math.sin(self._phase * 1.4))

        angle_deg = (math.degrees(self._phase) * (-1 if ring_cfg.direction == "backward" else 1)) % 360
        grad = QConicalGradient(QPointF(cx, cy), angle_deg)
        n = len(ring_colors)
        for i, col in enumerate(ring_colors):
            c = QColor(col)
            c.setAlphaF(pulse_alpha)
            grad.setColorAt(i / max(1, n), c)
        last_c = QColor(ring_colors[0])
        last_c.setAlphaF(pulse_alpha)
        grad.setColorAt(1.0, last_c)

        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QBrush(grad), 7.5))
        painter.drawEllipse(QPointF(cx, cy), radius, radius)

        # Inner infinity ring reflection
        inner_pen = QPen(QBrush(grad), 2.5)
        painter.setPen(inner_pen)
        painter.drawEllipse(QPointF(cx, cy), radius - 9, radius - 9)

        # Logo text in center
        logo_colors = _preview_colors_for_channel(logo_cfg, self._liquid_temp, enabled)
        logo_c = QColor(logo_colors[0])
        if enabled and logo_cfg.mode in ("breathing", "super-breathing", "pulse"):
            logo_c.setAlphaF(0.4 + 0.6 * (0.5 + 0.5 * math.sin(self._phase * 1.4)))
        font = QFont("Sans Serif", 10)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(logo_c)
        painter.drawText(QRectF(cx - 32, cy - 12, 64, 24), Qt.AlignmentFlag.AlignCenter, "NZXT")

        cap_font = QFont("Sans Serif", 8)
        painter.setFont(cap_font)
        painter.setPen(QColor("#8b97ab"))
        painter.drawText(QRectF(12, 6, 130, 16), Qt.AlignmentFlag.AlignCenter, "Kraken X (Halka + Logo)")

        # --- Right side: Smart Device V2 LED 1 & LED 2 strips ---
        strip_x = 160.0
        strip_w = max(80.0, rect.width() - strip_x - 20.0)

        self._draw_led_strip(
            painter,
            QRectF(strip_x, 34, strip_w, 26),
            "Smart Device V2 — LED Kanal 1",
            led1_cfg,
            enabled,
        )
        self._draw_led_strip(
            painter,
            QRectF(strip_x, 86, strip_w, 26),
            "Smart Device V2 — LED Kanal 2" + (" (LED 1 ile Senkron)" if self._rgb.smart_sync else ""),
            led2_cfg,
            enabled,
        )

    def _draw_led_strip(
        self,
        painter: QPainter,
        strip_rect: QRectF,
        title: str,
        ch: RgbChannelConfig,
        enabled: bool,
    ) -> None:
        painter.setFont(QFont("Sans Serif", 8))
        painter.setPen(QColor("#94a3b8"))
        painter.drawText(
            QRectF(strip_rect.left(), strip_rect.top() - 16, strip_rect.width(), 15),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            title,
        )

        colors = _preview_colors_for_channel(ch, self._liquid_temp, enabled)
        shift = (self._phase / (2.0 * math.pi)) * strip_rect.width()
        if ch.direction == "backward":
            shift = -shift

        grad = QLinearGradient(strip_rect.left() + shift * 0.25, strip_rect.top(), strip_rect.right(), strip_rect.top())
        grad.setSpread(QLinearGradient.Spread.ReflectSpread)
        if len(colors) == 1:
            grad.setColorAt(0.0, colors[0])
            grad.setColorAt(1.0, colors[0])
        else:
            for i, c in enumerate(colors):
                grad.setColorAt(i / (len(colors) - 1), c)

        painter.setBrush(QBrush(grad))
        painter.setPen(QPen(QColor("#334155"), 1))
        painter.drawRoundedRect(strip_rect, 6, 6)

        # Draw subtle individual LED dots
        led_count = 10
        step = strip_rect.width() / (led_count + 1)
        painter.setBrush(QBrush(QColor(255, 255, 255, 70 if enabled and ch.mode != "off" else 15)))
        painter.setPen(Qt.PenStyle.NoPen)
        for idx in range(1, led_count + 1):
            painter.drawEllipse(QPointF(strip_rect.left() + idx * step, strip_rect.center().y()), 3.0, 3.0)


class RgbStudioWidget(QWidget):
    """Comprehensive RGB & Lighting Studio for NZXT Kraken X and Smart Device V2."""

    apply_requested = pyqtSignal()

    CHANNEL_KEYS = (
        ("kraken_ring", "Kraken Halka"),
        ("kraken_logo", "Kraken Logo"),
        ("smart_led1", "Smart LED 1"),
        ("smart_led2", "Smart LED 2"),
    )

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._rgb = RgbLightingConfig()
        self._liquid_temp: Optional[float] = 32.0
        self._selected_channel: str = "kraken_ring"
        self._suppress = False
        self._channel_buttons: Dict[str, QPushButton] = {}
        self._color_buttons: List[QPushButton] = []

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

        # Live RGB visual preview
        self.preview = RgbPreviewWidget()
        layout.addWidget(self.preview)

        # Quick theme presets (2x3 grid)
        preset_lbl = QLabel("Hazır RGB Temaları (Tek Tık)")
        preset_lbl.setObjectName("subSectionTitle")
        layout.addWidget(preset_lbl)

        preset_grid = QGridLayout()
        preset_grid.setSpacing(6)
        for idx, (pkey, (plabel, _pcfg)) in enumerate(RGB_PRESETS.items()):
            btn = QPushButton(plabel)
            btn.setObjectName("presetButton")
            btn.clicked.connect(lambda _c, k=pkey: self._apply_preset(k))
            preset_grid.addWidget(btn, idx // 3, idx % 3)
        layout.addLayout(preset_grid)

        # Global toggles
        toggles_card = QFrame()
        toggles_card.setObjectName("subCard")
        t_grid = QGridLayout(toggles_card)
        t_grid.setContentsMargins(10, 8, 10, 8)
        t_grid.setSpacing(6)

        self.enabled_cb = QCheckBox("Aydınlatma Aktif")
        self.enabled_cb.setObjectName("trayCheckBox")
        self.enabled_cb.toggled.connect(self._on_global_toggle)

        self.emergency_red_cb = QCheckBox("Acil Durumda (>40°C / 0 RPM) Kırmızı Yak")
        self.emergency_red_cb.setObjectName("trayCheckBox")
        self.emergency_red_cb.toggled.connect(self._on_global_toggle)

        self.kraken_sync_cb = QCheckBox("Kraken Halka + Logo Senkronize")
        self.kraken_sync_cb.setObjectName("trayCheckBox")
        self.kraken_sync_cb.toggled.connect(self._on_global_toggle)

        self.smart_sync_cb = QCheckBox("Smart Device LED 1 + LED 2 Senkronize")
        self.smart_sync_cb.setObjectName("trayCheckBox")
        self.smart_sync_cb.toggled.connect(self._on_global_toggle)

        t_grid.addWidget(self.enabled_cb, 0, 0)
        t_grid.addWidget(self.emergency_red_cb, 0, 1)
        t_grid.addWidget(self.kraken_sync_cb, 1, 0)
        t_grid.addWidget(self.smart_sync_cb, 1, 1)
        layout.addWidget(toggles_card)

        # Target channel selector
        chan_row = QHBoxLayout()
        chan_row.setSpacing(6)
        for key, label in self.CHANNEL_KEYS:
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setObjectName("channelTabButton")
            btn.clicked.connect(lambda _c, k=key: self._select_channel(k))
            self._channel_buttons[key] = btn
            chan_row.addWidget(btn)
        layout.addLayout(chan_row)

        # Channel detailed editor card
        editor = QFrame()
        editor.setObjectName("subCard")
        e_layout = QVBoxLayout(editor)
        e_layout.setContentsMargins(10, 10, 10, 10)
        e_layout.setSpacing(8)

        # Row 1: Effect mode (aligned label width)
        mode_row = QHBoxLayout()
        m_lbl = QLabel("Efekt")
        m_lbl.setFixedWidth(68)
        m_lbl.setObjectName("mutedLabel")
        mode_row.addWidget(m_lbl)
        self.mode_combo = QComboBox()
        self.mode_combo.currentIndexChanged.connect(self._on_editor_changed)
        mode_row.addWidget(self.mode_combo, stretch=1)
        e_layout.addLayout(mode_row)

        # Row 2: Speed & Direction
        sd_row = QHBoxLayout()
        sd_row.setSpacing(8)
        sp_lbl = QLabel("Hız")
        sp_lbl.setFixedWidth(68)
        sp_lbl.setObjectName("mutedLabel")
        sd_row.addWidget(sp_lbl)
        self.speed_combo = QComboBox()
        for sk, sl in RGB_SPEEDS:
            self.speed_combo.addItem(sl, sk)
        self.speed_combo.currentIndexChanged.connect(self._on_editor_changed)
        sd_row.addWidget(self.speed_combo, stretch=1)

        dir_lbl = QLabel("Yön")
        dir_lbl.setObjectName("mutedLabel")
        sd_row.addWidget(dir_lbl)
        self.dir_combo = QComboBox()
        for dk, dl in RGB_DIRECTIONS:
            self.dir_combo.addItem(dl, dk)
        self.dir_combo.currentIndexChanged.connect(self._on_editor_changed)
        sd_row.addWidget(self.dir_combo, stretch=1)
        e_layout.addLayout(sd_row)

        # Row 3: Brightness slider
        br_row = QHBoxLayout()
        br_lbl = QLabel("Parlaklık")
        br_lbl.setFixedWidth(68)
        br_lbl.setObjectName("mutedLabel")
        br_row.addWidget(br_lbl)
        self.brightness_slider = QSlider(Qt.Orientation.Horizontal)
        self.brightness_slider.setRange(10, 100)
        self.brightness_slider.valueChanged.connect(self._on_brightness_changed)
        self.brightness_lbl = QLabel("%100")
        self.brightness_lbl.setMinimumWidth(38)
        self.brightness_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        br_row.addWidget(self.brightness_slider, stretch=1)
        br_row.addWidget(self.brightness_lbl)
        e_layout.addLayout(br_row)

        # Row 4: Multi-color palette editor (1-8 colors)
        pal_hdr = QHBoxLayout()
        self.palette_info_lbl = QLabel("Renk Paleti (tıklayıp renk seç):")
        self.palette_info_lbl.setObjectName("mutedLabel")
        self.add_color_btn = QPushButton("+ Renk")
        self.add_color_btn.setObjectName("miniButton")
        self.add_color_btn.clicked.connect(self._add_color)
        self.remove_color_btn = QPushButton("- Sil")
        self.remove_color_btn.setObjectName("miniButton")
        self.remove_color_btn.clicked.connect(self._remove_color)
        pal_hdr.addWidget(self.palette_info_lbl)
        pal_hdr.addStretch()
        pal_hdr.addWidget(self.add_color_btn)
        pal_hdr.addWidget(self.remove_color_btn)
        e_layout.addLayout(pal_hdr)

        self.palette_row = QHBoxLayout()
        self.palette_row.setSpacing(6)
        e_layout.addLayout(self.palette_row)

        # Quick accent swatches
        quick_row = QHBoxLayout()
        quick_row.setSpacing(5)
        q_lbl = QLabel("Hızlı Renk:")
        q_lbl.setObjectName("mutedLabel")
        quick_row.addWidget(q_lbl)
        for hex_c in QUICK_SWATCHES:
            sw = QPushButton("")
            sw.setFixedSize(22, 22)
            sw.setStyleSheet(
                f"background-color: #{hex_c}; border: 1px solid #475569; border-radius: 4px;"
            )
            sw.setToolTip(f"#{hex_c.upper()}")
            sw.clicked.connect(lambda _c, hx=hex_c: self._apply_quick_swatch(hx))
            quick_row.addWidget(sw)
        quick_row.addStretch()
        e_layout.addLayout(quick_row)

        layout.addWidget(editor)
        layout.addStretch()

        scroll.setWidget(content)
        outer.addWidget(scroll, stretch=1)

        # Bottom action buttons
        act_row = QHBoxLayout()
        act_row.setSpacing(8)
        self.off_btn = QPushButton("Tüm Işıkları Kapat")
        self.off_btn.setObjectName("secondaryButton")
        self.off_btn.clicked.connect(self._turn_all_off)

        self.apply_btn = QPushButton("RGB Aydınlatmayı Uygula ve Kaydet")
        self.apply_btn.setObjectName("primaryButton")
        self.apply_btn.clicked.connect(self.apply_requested.emit)

        act_row.addWidget(self.off_btn)
        act_row.addWidget(self.apply_btn, stretch=1)
        outer.addLayout(act_row)

        self._select_channel("kraken_ring")

    def _current_channel_cfg(self) -> RgbChannelConfig:
        return getattr(self._rgb, self._selected_channel)

    def _is_kraken_channel(self, key: str) -> bool:
        return key.startswith("kraken_")

    def _populate_mode_combo(self, is_kraken: bool) -> None:
        self.mode_combo.clear()
        for spec in RGB_MODES:
            if not is_kraken and spec.key in KRAKEN_ONLY_MODES:
                continue
            self.mode_combo.addItem(spec.label, spec.key)

    def _select_channel(self, key: str) -> None:
        self._selected_channel = key
        for k, btn in self._channel_buttons.items():
            btn.setChecked(k == key)
        self._load_channel_into_editor()

    def _load_channel_into_editor(self) -> None:
        self._suppress = True
        try:
            is_kraken = self._is_kraken_channel(self._selected_channel)
            self._populate_mode_combo(is_kraken)
            ch = self._current_channel_cfg().sanitized(allow_kraken_only=is_kraken)
            setattr(self._rgb, self._selected_channel, ch)

            m_idx = self.mode_combo.findData(ch.mode)
            self.mode_combo.setCurrentIndex(max(0, m_idx))

            s_idx = self.speed_combo.findData(ch.speed)
            self.speed_combo.setCurrentIndex(max(0, s_idx))

            d_idx = self.dir_combo.findData(ch.direction)
            self.dir_combo.setCurrentIndex(max(0, d_idx))

            self.brightness_slider.setValue(ch.brightness)
            self.brightness_lbl.setText(f"%{ch.brightness}")
            self._refresh_mode_constraints(ch)
            self._rebuild_palette_swatches(ch)
        finally:
            self._suppress = False
        self.preview.set_state(self._rgb, self._liquid_temp)

    def _refresh_mode_constraints(self, ch: RgbChannelConfig) -> None:
        spec = RGB_MODE_MAP[ch.mode]
        self.speed_combo.setEnabled(spec.supports_speed)
        self.dir_combo.setEnabled(spec.supports_direction)
        self.brightness_slider.setEnabled(ch.mode != "off")

        if spec.max_colors == 0:
            if ch.mode == "liquid-temp":
                self.palette_info_lbl.setText("Canlı Renk: Sıvı sıcaklığına göre otomatik hesaplanır (25°C→40°C)")
            else:
                self.palette_info_lbl.setText("Bu efekt kendi gökkuşağı/donanım renklerini kullanır.")
            self.add_color_btn.setEnabled(False)
            self.remove_color_btn.setEnabled(False)
        else:
            self.palette_info_lbl.setText(
                f"Renk Paleti ({len(ch.colors)}/{spec.max_colors} renk — değiştirmek için kutuya tıkla):"
            )
            self.add_color_btn.setEnabled(len(ch.colors) < spec.max_colors)
            self.remove_color_btn.setEnabled(len(ch.colors) > spec.min_colors)

    def _rebuild_palette_swatches(self, ch: RgbChannelConfig) -> None:
        while self.palette_row.count():
            item = self.palette_row.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._color_buttons.clear()

        if not ch.colors:
            placeholder = QLabel("—")
            placeholder.setObjectName("mutedLabel")
            self.palette_row.addWidget(placeholder)
            self.palette_row.addStretch()
            return

        for idx, hex_color in enumerate(ch.colors):
            btn = QPushButton(f"#{hex_color.upper()}")
            btn.setFixedHeight(30)
            btn.setMinimumWidth(68)
            col = QColor("#" + hex_color)
            luma = 0.299 * col.red() + 0.587 * col.green() + 0.114 * col.blue()
            fg = "#0f172a" if luma > 145 else "#f8fafc"
            btn.setStyleSheet(
                f"background-color: #{hex_color}; color: {fg}; border: 1px solid #3a4252; "
                "border-radius: 4px; font-weight: 600; font-size: 11px; padding: 2px 6px;"
            )
            btn.clicked.connect(lambda _c, i=idx: self._pick_color(i))
            self._color_buttons.append(btn)
            self.palette_row.addWidget(btn)
        self.palette_row.addStretch()

    def _pick_color(self, idx: int) -> None:
        ch = self._current_channel_cfg()
        if idx >= len(ch.colors):
            return
        initial = QColor("#" + ch.colors[idx])
        chosen = QColorDialog.getColor(initial, self, "RGB Renk Seç")
        if chosen.isValid():
            ch.colors[idx] = normalize_hex_color(chosen.name())
            self._load_channel_into_editor()

    def _apply_quick_swatch(self, hex_color: str) -> None:
        ch = self._current_channel_cfg()
        spec = RGB_MODE_MAP[ch.mode]
        if spec.max_colors == 0:
            # Switch smoothly to fixed mode with the selected quick color
            ch.mode = "fixed"
            ch.colors = [hex_color]
        else:
            if not ch.colors:
                ch.colors = [hex_color]
            else:
                ch.colors[0] = hex_color
        self._rgb.enabled = True
        self.enabled_cb.setChecked(True)
        self._load_channel_into_editor()

    def _add_color(self) -> None:
        ch = self._current_channel_cfg()
        spec = RGB_MODE_MAP[ch.mode]
        if len(ch.colors) < spec.max_colors:
            next_c = QUICK_SWATCHES[len(ch.colors) % len(QUICK_SWATCHES)]
            ch.colors.append(next_c)
            self._load_channel_into_editor()

    def _remove_color(self) -> None:
        ch = self._current_channel_cfg()
        spec = RGB_MODE_MAP[ch.mode]
        if len(ch.colors) > spec.min_colors:
            ch.colors.pop()
            self._load_channel_into_editor()

    def _on_brightness_changed(self, value: int) -> None:
        self.brightness_lbl.setText(f"%{value}")
        self._on_editor_changed()

    def _on_editor_changed(self) -> None:
        if self._suppress:
            return
        is_kraken = self._is_kraken_channel(self._selected_channel)
        ch = self._current_channel_cfg()
        ch.mode = str(self.mode_combo.currentData())
        ch.speed = str(self.speed_combo.currentData())
        ch.direction = str(self.dir_combo.currentData())
        ch.brightness = self.brightness_slider.value()
        sanitized = ch.sanitized(allow_kraken_only=is_kraken)
        setattr(self._rgb, self._selected_channel, sanitized)

        self._suppress = True
        self._refresh_mode_constraints(sanitized)
        self._rebuild_palette_swatches(sanitized)
        self._suppress = False
        self.preview.set_state(self._rgb, self._liquid_temp)

    def _on_global_toggle(self) -> None:
        if self._suppress:
            return
        self._rgb.enabled = self.enabled_cb.isChecked()
        self._rgb.emergency_red_alert = self.emergency_red_cb.isChecked()
        self._rgb.kraken_sync = self.kraken_sync_cb.isChecked()
        self._rgb.smart_sync = self.smart_sync_cb.isChecked()
        self._channel_buttons["kraken_logo"].setEnabled(not self._rgb.kraken_sync)
        self._channel_buttons["smart_led2"].setEnabled(not self._rgb.smart_sync)
        self.preview.set_state(self._rgb, self._liquid_temp)

    def _apply_preset(self, preset_key: str) -> None:
        if preset_key not in RGB_PRESETS:
            return
        _, preset_cfg = RGB_PRESETS[preset_key]
        self.load_from_rgb(copy.deepcopy(preset_cfg))
        self.apply_requested.emit()

    def _turn_all_off(self) -> None:
        self._apply_preset("stealth")

    def load_from_rgb(self, rgb: RgbLightingConfig) -> None:
        self._rgb = copy.deepcopy(rgb.sanitized())
        self._suppress = True
        try:
            self.enabled_cb.setChecked(self._rgb.enabled)
            self.emergency_red_cb.setChecked(self._rgb.emergency_red_alert)
            self.kraken_sync_cb.setChecked(self._rgb.kraken_sync)
            self.smart_sync_cb.setChecked(self._rgb.smart_sync)
            self._channel_buttons["kraken_logo"].setEnabled(not self._rgb.kraken_sync)
            self._channel_buttons["smart_led2"].setEnabled(not self._rgb.smart_sync)
        finally:
            self._suppress = False
        self._load_channel_into_editor()

    def to_rgb_config(self) -> RgbLightingConfig:
        return copy.deepcopy(self._rgb.sanitized())

    def set_live_liquid_temp(self, temp_c: Optional[float]) -> None:
        self._liquid_temp = temp_c
        self.preview.set_state(self._rgb, temp_c)
