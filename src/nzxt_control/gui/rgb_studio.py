"""Detailed RGB & Lighting Studio widget with live animated Kraken & LED strip preview."""

from __future__ import annotations

import copy
import math
from typing import Dict, List, Optional

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QConicalGradient,
    QFont,
    QLinearGradient,
    QPainter,
    QPen,
    QRadialGradient,
)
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
    DYNAMIC_THERMAL_MODES,
    KRAKEN_LOGO_MAX_SUPER_FIXED_LEDS,
    KRAKEN_LOGO_SUPPORTED_MODES,
    KRAKEN_MAX_SUPER_FIXED_LEDS,
    KRAKEN_ONLY_MODES,
    RGB_DIRECTIONS,
    RGB_MODES,
    RGB_MODE_MAP,
    RGB_PRESETS,
    RGB_SPEEDS,
    RgbChannelConfig,
    RgbLightingConfig,
    SMART_MAX_SUPER_FIXED_LEDS,
    build_gradient_colors,
    build_rainbow_colors,
    normalize_hex_color,
    scale_hex_brightness,
    temp_to_hex_color,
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
    cpu_temp_c: Optional[float],
    gpu_temp_c: Optional[float],
    enabled: bool,
) -> List[QColor]:
    if not enabled or ch.mode == "off":
        return [QColor("#1e293b")]
    if ch.mode == "liquid-temp":
        return [QColor("#" + temp_to_hex_color(liquid_temp_c, "liquid", ch.brightness))]
    if ch.mode == "cpu-temp":
        return [QColor("#" + temp_to_hex_color(cpu_temp_c, "cpu", ch.brightness))]
    if ch.mode == "gpu-temp":
        return [QColor("#" + temp_to_hex_color(gpu_temp_c, "gpu", ch.brightness))]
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
        self._cpu_temp: Optional[float] = 52.0
        self._gpu_temp: Optional[float] = 55.0
        self._phase: float = 0.0
        self.setMinimumHeight(138)
        self.setMaximumHeight(150)

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(80)
        self._anim_timer.timeout.connect(self._tick_anim)
        self._anim_timer.start()

    def set_state(
        self,
        rgb: RgbLightingConfig,
        liquid_temp: Optional[float],
        cpu_temp: Optional[float] = None,
        gpu_temp: Optional[float] = None,
    ) -> None:
        self._rgb = copy.deepcopy(rgb.sanitized())
        self._liquid_temp = liquid_temp
        if cpu_temp is not None:
            self._cpu_temp = cpu_temp
        if gpu_temp is not None:
            self._gpu_temp = gpu_temp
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

        ring_colors = _preview_colors_for_channel(
            ring_cfg, self._liquid_temp, self._cpu_temp, self._gpu_temp, enabled
        )

        # Subtle ambient radial glow behind Kraken pump ring
        if enabled and ring_cfg.mode != "off":
            bloom = QRadialGradient(QPointF(cx, cy), radius + 16)
            glow_c = QColor(ring_colors[0])
            glow_c.setAlpha(45)
            bloom.setColorAt(0.45, glow_c)
            bloom.setColorAt(1.0, QColor(0, 0, 0, 0))
            painter.setBrush(QBrush(bloom))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPointF(cx, cy), radius + 16, radius + 16)

        # Outer matte metallic pump cap
        painter.setBrush(QBrush(QColor("#0c0e13")))
        painter.setPen(QPen(QColor("#2c3240"), 1.6))
        painter.drawEllipse(QPointF(cx, cy), radius + 7, radius + 7)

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
        painter.setPen(QPen(QBrush(grad), 6.5))
        painter.drawEllipse(QPointF(cx, cy), radius, radius)

        # Dual inner infinity-mirror depth reflections
        painter.setPen(QPen(QBrush(grad), 2.2))
        painter.drawEllipse(QPointF(cx, cy), radius - 8, radius - 8)
        painter.setPen(QPen(QBrush(grad), 1.0))
        painter.drawEllipse(QPointF(cx, cy), radius - 14, radius - 14)

        # Logo text in center
        logo_colors = _preview_colors_for_channel(
            logo_cfg, self._liquid_temp, self._cpu_temp, self._gpu_temp, enabled
        )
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

        colors = _preview_colors_for_channel(
            ch, self._liquid_temp, self._cpu_temp, self._gpu_temp, enabled
        )
        if ch.mode == "super-fixed" and len(colors) > 1:
            painter.setBrush(QBrush(QColor("#0f1217")))
            painter.setPen(QPen(QColor("#2c323e"), 1))
            painter.drawRoundedRect(strip_rect, 5, 5)
            pad = 4.0
            cell_w = (strip_rect.width() - pad * 2) / len(colors)
            for idx, col in enumerate(colors):
                r = QRectF(
                    strip_rect.left() + pad + idx * cell_w + 0.6,
                    strip_rect.top() + 4,
                    max(2.0, cell_w - 1.2),
                    strip_rect.height() - 8,
                )
                painter.fillRect(r, col)
            return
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
        self._cpu_temp: Optional[float] = 52.0
        self._gpu_temp: Optional[float] = 55.0
        self._selected_channel: str = "kraken_ring"
        self._brush_color: str = "4f8cff"
        self._suppress = False
        self._channel_buttons: Dict[str, QPushButton] = {}
        self._color_buttons: List[QPushButton] = []
        self._led_buttons: List[QPushButton] = []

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

        # Quick theme presets (2x3 grid with subtle color-strip preview accents)
        preset_lbl = QLabel("Hazır RGB Temaları")
        preset_lbl.setObjectName("subSectionTitle")
        layout.addWidget(preset_lbl)

        preset_accents = {
            "thermal": "#34c77b",
            "cyberpunk": "#ec4899",
            "arctic": "#38bdf8",
            "rainbow": "#a855f7",
            "crimson": "#e05252",
            "stealth": "#4b5563",
        }
        preset_grid = QGridLayout()
        preset_grid.setSpacing(6)
        for idx, (pkey, (plabel, _pcfg)) in enumerate(RGB_PRESETS.items()):
            btn = QPushButton(plabel)
            btn.setObjectName("presetButton")
            accent = preset_accents.get(pkey, "#4f8cff")
            btn.setStyleSheet(
                f"QPushButton {{ border-left: 3px solid {accent}; text-align: left; padding-left: 10px; }}"
            )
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

        # Target channel connected segmented bar
        chan_row = QHBoxLayout()
        chan_row.setSpacing(0)
        total_ch = len(self.CHANNEL_KEYS)
        for idx, (key, label) in enumerate(self.CHANNEL_KEYS):
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setObjectName("segLeft" if idx == 0 else ("segRight" if idx == total_ch - 1 else "segMid"))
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

        # Dedicated Per-LED Painter (shown automatically when mode == "super-fixed", up to 40 LEDs)
        self.per_led_panel = QFrame()
        self.per_led_panel.setObjectName("subCard")
        pl_layout = QVBoxLayout(self.per_led_panel)
        pl_layout.setContentsMargins(8, 8, 8, 8)
        pl_layout.setSpacing(6)

        pl_bar = QHBoxLayout()
        pl_bar.setSpacing(6)
        pl_bar.addWidget(QLabel("LED Sayısı:"))
        self.led_count_combo = QComboBox()
        self.led_count_combo.currentIndexChanged.connect(self._on_led_count_changed)
        pl_bar.addWidget(self.led_count_combo)

        self.brush_btn = QPushButton("Fırça")
        self.brush_btn.setFixedHeight(24)
        self.brush_btn.clicked.connect(self._pick_brush_color)
        pl_bar.addWidget(self.brush_btn)

        fill_btn = QPushButton("Tümünü Boya")
        fill_btn.setObjectName("miniButton")
        fill_btn.clicked.connect(self._fill_all_leds)
        grad_btn = QPushButton("Gradyan")
        grad_btn.setObjectName("miniButton")
        grad_btn.clicked.connect(self._fill_gradient_leds)
        rain_btn = QPushButton("Gökkuşağı")
        rain_btn.setObjectName("miniButton")
        rain_btn.clicked.connect(self._fill_rainbow_leds)
        pl_bar.addWidget(fill_btn)
        pl_bar.addWidget(grad_btn)
        pl_bar.addWidget(rain_btn)
        pl_bar.addStretch()
        pl_layout.addLayout(pl_bar)

        self.led_grid = QGridLayout()
        self.led_grid.setSpacing(4)
        pl_layout.addLayout(self.led_grid)
        self.per_led_panel.setVisible(False)
        e_layout.addWidget(self.per_led_panel)
        self._update_brush_button()

        # Quick circular accent swatches
        quick_row = QHBoxLayout()
        quick_row.setSpacing(7)
        q_lbl = QLabel("Hızlı Renk")
        q_lbl.setFixedWidth(68)
        q_lbl.setObjectName("mutedLabel")
        quick_row.addWidget(q_lbl)
        for hex_c in QUICK_SWATCHES:
            sw = QPushButton("")
            sw.setFixedSize(20, 20)
            sw.setStyleSheet(
                f"background-color: #{hex_c}; border: 1px solid #3a4252; border-radius: 10px; padding: 0;"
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

        # Bottom action buttons (right-aligned CTA hierarchy matching Curve tab)
        act_row = QHBoxLayout()
        act_row.setSpacing(8)
        act_row.addStretch()

        self.apply_btn = QPushButton("RGB Aydınlatmayı Uygula ve Kaydet")
        self.apply_btn.setObjectName("primaryButton")
        self.apply_btn.clicked.connect(self.apply_requested.emit)

        self.off_btn = QPushButton("Tüm Işıkları Kapat")
        self.off_btn.setObjectName("secondaryButton")
        self.off_btn.clicked.connect(self._turn_all_off)

        act_row.addWidget(self.apply_btn)
        act_row.addWidget(self.off_btn)
        outer.addLayout(act_row)

        self._select_channel("kraken_ring")

    def _current_channel_cfg(self) -> RgbChannelConfig:
        return getattr(self._rgb, self._selected_channel)

    def _is_kraken_channel(self, key: str) -> bool:
        return key.startswith("kraken_")

    def _populate_mode_combo(self, is_kraken: bool, is_kraken_logo: bool = False) -> None:
        self.mode_combo.clear()
        for spec in RGB_MODES:
            if not is_kraken and spec.key in KRAKEN_ONLY_MODES:
                continue
            if is_kraken_logo and spec.key not in KRAKEN_LOGO_SUPPORTED_MODES:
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
            is_logo = self._selected_channel == "kraken_logo"
            self._populate_mode_combo(is_kraken, is_kraken_logo=is_logo)
            ch = self._current_channel_cfg().sanitized(
                allow_kraken_only=is_kraken,
                is_kraken_logo=is_logo,
            )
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
        self.preview.set_state(self._rgb, self._liquid_temp, self._cpu_temp, self._gpu_temp)

    def _refresh_mode_constraints(self, ch: RgbChannelConfig) -> None:
        spec = RGB_MODE_MAP[ch.mode]
        is_kraken = self._is_kraken_channel(self._selected_channel)
        is_logo = self._selected_channel == "kraken_logo"
        is_per_led = ch.mode == "super-fixed"
        if is_per_led:
            if is_logo:
                max_c = KRAKEN_LOGO_MAX_SUPER_FIXED_LEDS
            else:
                max_c = KRAKEN_MAX_SUPER_FIXED_LEDS if is_kraken else SMART_MAX_SUPER_FIXED_LEDS
        else:
            max_c = spec.max_colors

        self.speed_combo.setEnabled(spec.supports_speed)
        self.dir_combo.setEnabled(spec.supports_direction)
        self.brightness_slider.setEnabled(ch.mode != "off")
        self.per_led_panel.setVisible(is_per_led)

        if is_per_led:
            self.palette_info_lbl.setText(
                f"Tekil LED Boyama ({len(ch.colors)}/{max_c} LED — fırça rengini seçip LED kutularına tıkla):"
            )
            self.add_color_btn.setEnabled(False)
            self.remove_color_btn.setEnabled(False)
            self._rebuild_per_led_grid(ch, max_c)
        elif max_c == 0:
            if ch.mode in DYNAMIC_THERMAL_MODES:
                src_map = {"liquid-temp": "Sıvı", "cpu-temp": "CPU", "gpu-temp": "GPU"}
                self.palette_info_lbl.setText(
                    f"Canlı Termal Renk: {src_map.get(ch.mode, 'Sıvı')} sıcaklığına göre otomatik hesaplanır."
                )
            else:
                self.palette_info_lbl.setText("Bu efekt kendi donanım/gökkuşağı renklerini kullanır.")
            self.add_color_btn.setEnabled(False)
            self.remove_color_btn.setEnabled(False)
        else:
            self.palette_info_lbl.setText(
                f"Renk Paleti ({len(ch.colors)}/{max_c} renk — değiştirmek için kutuya tıkla):"
            )
            self.add_color_btn.setEnabled(len(ch.colors) < max_c)
            self.remove_color_btn.setEnabled(len(ch.colors) > spec.min_colors)

    def _update_brush_button(self) -> None:
        col = QColor("#" + self._brush_color)
        luma = 0.299 * col.red() + 0.587 * col.green() + 0.114 * col.blue()
        fg = "#0f172a" if luma > 145 else "#f8fafc"
        self.brush_btn.setText(f"Fırça #{self._brush_color.upper()}")
        self.brush_btn.setStyleSheet(
            f"background-color: #{self._brush_color}; color: {fg}; border: 1px solid #3a4252; "
            "border-radius: 4px; font-size: 11px; font-weight: 600; padding: 2px 8px;"
        )

    def _pick_brush_color(self) -> None:
        chosen = QColorDialog.getColor(QColor("#" + self._brush_color), self, "LED Fırça Rengi Seç")
        if chosen.isValid():
            self._brush_color = normalize_hex_color(chosen.name())
            self._update_brush_button()

    def _rebuild_per_led_grid(self, ch: RgbChannelConfig, max_leds: int) -> None:
        # Populate valid LED count presets (1 for Kraken logo, 8 for Kraken ring, 8..40 for Smart Device V2)
        if max_leds <= 1:
            options = [1]
        elif max_leds <= 8:
            options = [8]
        else:
            options = [8, 10, 16, 20, 30, 40]
        cur_len = len(ch.colors)
        if cur_len not in options:
            target_len = min(options, key=lambda n: abs(n - max(8, cur_len)))
            while len(ch.colors) < target_len:
                ch.colors.append(ch.colors[-1] if ch.colors else self._brush_color)
            ch.colors = ch.colors[:target_len]
            cur_len = target_len

        self.led_count_combo.blockSignals(True)
        self.led_count_combo.clear()
        for opt in options:
            self.led_count_combo.addItem(f"{opt} LED", opt)
        idx = self.led_count_combo.findData(cur_len)
        self.led_count_combo.setCurrentIndex(max(0, idx))
        self.led_count_combo.blockSignals(False)

        while self.led_grid.count():
            item = self.led_grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._led_buttons.clear()

        cols = 8 if cur_len == 8 else 10
        for i, hx in enumerate(ch.colors):
            btn = QPushButton(str(i + 1))
            btn.setFixedSize(26, 24)
            col = QColor("#" + hx)
            luma = 0.299 * col.red() + 0.587 * col.green() + 0.114 * col.blue()
            fg = "#0f172a" if luma > 145 else "#f8fafc"
            btn.setStyleSheet(
                f"background-color: #{hx}; color: {fg}; border: 1px solid #2d333f; "
                "border-radius: 3px; font-size: 10px; font-weight: 600; padding: 0;"
            )
            btn.setToolTip(f"LED {i + 1}: #{hx.upper()} (tıklayıp boya)")
            btn.clicked.connect(lambda _c, led_idx=i: self._paint_single_led(led_idx))
            self._led_buttons.append(btn)
            self.led_grid.addWidget(btn, i // cols, i % cols)

    def _on_led_count_changed(self) -> None:
        if self._suppress:
            return
        ch = self._current_channel_cfg()
        target = int(self.led_count_combo.currentData() or 8)
        while len(ch.colors) < target:
            ch.colors.append(ch.colors[-1] if ch.colors else self._brush_color)
        ch.colors = ch.colors[:target]
        self._load_channel_into_editor()

    def _paint_single_led(self, idx: int) -> None:
        ch = self._current_channel_cfg()
        if idx < len(ch.colors):
            ch.colors[idx] = self._brush_color
            self._load_channel_into_editor()

    def _fill_all_leds(self) -> None:
        ch = self._current_channel_cfg()
        ch.colors = [self._brush_color for _ in range(max(1, len(ch.colors)))]
        self._load_channel_into_editor()

    def _fill_gradient_leds(self) -> None:
        ch = self._current_channel_cfg()
        start_c = ch.colors[0] if ch.colors else "00d4ff"
        end_c = self._brush_color if self._brush_color != start_c else "7c3aed"
        ch.colors = build_gradient_colors(start_c, end_c, max(1, len(ch.colors)))
        self._load_channel_into_editor()

    def _fill_rainbow_leds(self) -> None:
        ch = self._current_channel_cfg()
        ch.colors = build_rainbow_colors(max(1, len(ch.colors)))
        self._load_channel_into_editor()

    def _rebuild_palette_swatches(self, ch: RgbChannelConfig) -> None:
        while self.palette_row.count():
            item = self.palette_row.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._color_buttons.clear()

        if not ch.colors or ch.mode == "super-fixed":
            placeholder = QLabel("—" if not ch.colors else "Aşağıdaki tekil LED kutularından boyayın.")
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
        self._brush_color = hex_color
        self._update_brush_button()
        ch = self._current_channel_cfg()
        if ch.mode == "super-fixed":
            return
        spec = RGB_MODE_MAP[ch.mode]
        if spec.max_colors == 0:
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
        is_logo = self._selected_channel == "kraken_logo"
        ch = self._current_channel_cfg()
        ch.mode = str(self.mode_combo.currentData())
        ch.speed = str(self.speed_combo.currentData())
        ch.direction = str(self.dir_combo.currentData())
        ch.brightness = self.brightness_slider.value()
        sanitized = ch.sanitized(allow_kraken_only=is_kraken, is_kraken_logo=is_logo)
        setattr(self._rgb, self._selected_channel, sanitized)

        self._suppress = True
        self._refresh_mode_constraints(sanitized)
        self._rebuild_palette_swatches(sanitized)
        self._suppress = False
        self.preview.set_state(self._rgb, self._liquid_temp, self._cpu_temp, self._gpu_temp)

    def _on_global_toggle(self) -> None:
        if self._suppress:
            return
        self._rgb.enabled = self.enabled_cb.isChecked()
        self._rgb.emergency_red_alert = self.emergency_red_cb.isChecked()
        self._rgb.kraken_sync = self.kraken_sync_cb.isChecked()
        self._rgb.smart_sync = self.smart_sync_cb.isChecked()
        self._channel_buttons["kraken_logo"].setEnabled(not self._rgb.kraken_sync)
        self._channel_buttons["smart_led2"].setEnabled(not self._rgb.smart_sync)
        if self._rgb.kraken_sync and self._selected_channel == "kraken_logo":
            self._select_channel("kraken_ring")
            return
        if self._rgb.smart_sync and self._selected_channel == "smart_led2":
            self._select_channel("smart_led1")
            return
        self.preview.set_state(self._rgb, self._liquid_temp, self._cpu_temp, self._gpu_temp)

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

    def set_live_temps(
        self,
        liquid_temp: Optional[float],
        cpu_temp: Optional[float] = None,
        gpu_temp: Optional[float] = None,
    ) -> None:
        self._liquid_temp = liquid_temp
        if cpu_temp is not None:
            self._cpu_temp = cpu_temp
        if gpu_temp is not None:
            self._gpu_temp = gpu_temp
        self.preview.set_state(self._rgb, liquid_temp, self._cpu_temp, self._gpu_temp)

    def set_live_liquid_temp(self, temp_c: Optional[float]) -> None:
        self.set_live_temps(temp_c)
