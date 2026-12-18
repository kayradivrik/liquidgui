"""RGB lighting models, liquidctl effect catalog, presets, and liquid-temperature color mapping."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Tuple

HEX_COLOR_RE = re.compile(r"^[0-9a-fA-F]{6}$")

# Speed options supported natively by liquidctl NZXT drivers
RGB_SPEEDS: Tuple[Tuple[str, str], ...] = (
    ("slowest", "En Yavaş"),
    ("slower", "Yavaş"),
    ("normal", "Normal"),
    ("faster", "Hızlı"),
    ("fastest", "En Hızlı"),
)
VALID_RGB_SPEEDS = {k for k, _ in RGB_SPEEDS}

RGB_DIRECTIONS: Tuple[Tuple[str, str], ...] = (
    ("forward", "İleri"),
    ("backward", "Geri"),
)
VALID_RGB_DIRECTIONS = {k for k, _ in RGB_DIRECTIONS}


@dataclass(frozen=True)
class RgbModeSpec:
    """Metadata describing a lighting mode's color count, speed, and direction support."""

    key: str
    label: str
    min_colors: int
    max_colors: int
    supports_speed: bool = True
    supports_direction: bool = False
    software_dynamic: bool = False


# Complete effect catalog for NZXT Kraken X (X2/X3) and Smart Device V2
RGB_MODES: Tuple[RgbModeSpec, ...] = (
    RgbModeSpec("liquid-temp", "Sıvı Sıcaklığı (Canlı)", 0, 0, supports_speed=False, software_dynamic=True),
    RgbModeSpec("cpu-temp", "CPU Sıcaklığı (Canlı)", 0, 0, supports_speed=False, software_dynamic=True),
    RgbModeSpec("gpu-temp", "GPU Sıcaklığı (Canlı)", 0, 0, supports_speed=False, software_dynamic=True),
    RgbModeSpec("fixed", "Sabit Renk", 1, 1, supports_speed=False),
    RgbModeSpec("super-fixed", "Tekil LED Boyama (8–40 LED)", 1, 40, supports_speed=False),
    RgbModeSpec("breathing", "Nefes Alma", 1, 8, supports_speed=True),
    RgbModeSpec("super-breathing", "Süper Nefes", 1, 8, supports_speed=True),
    RgbModeSpec("fading", "Yumuşak Renk Geçişi", 2, 8, supports_speed=True),
    RgbModeSpec("pulse", "Nabız (Pulse)", 1, 8, supports_speed=True),
    RgbModeSpec("spectrum-wave", "Gökkuşağı Dalgası", 0, 0, supports_speed=True, supports_direction=True),
    RgbModeSpec("rainbow-flow", "Gökkuşağı Akışı", 0, 0, supports_speed=True, supports_direction=True),
    RgbModeSpec("super-rainbow", "Süper Gökkuşağı", 0, 0, supports_speed=True, supports_direction=True),
    RgbModeSpec("rainbow-pulse", "Gökkuşağı Nabız", 0, 0, supports_speed=True, supports_direction=True),
    RgbModeSpec("marquee-3", "Kayan Işık (3 LED)", 1, 1, supports_speed=True, supports_direction=True),
    RgbModeSpec("marquee-4", "Kayan Işık (4 LED)", 1, 1, supports_speed=True, supports_direction=True),
    RgbModeSpec("marquee-5", "Kayan Işık (5 LED)", 1, 1, supports_speed=True, supports_direction=True),
    RgbModeSpec("marquee-6", "Kayan Işık (6 LED)", 1, 1, supports_speed=True, supports_direction=True),
    RgbModeSpec("covering-marquee", "Örten Kayan Işık", 1, 8, supports_speed=True, supports_direction=True),
    RgbModeSpec("alternating-3", "Değişimli (3 LED)", 2, 2, supports_speed=True, supports_direction=True),
    RgbModeSpec("alternating-4", "Değişimli (4 LED)", 2, 2, supports_speed=True, supports_direction=True),
    RgbModeSpec("moving-alternating-3", "Hareketli Değişimli (3)", 2, 2, supports_speed=True, supports_direction=True),
    RgbModeSpec("moving-alternating-4", "Hareketli Değişimli (4)", 2, 2, supports_speed=True, supports_direction=True),
    RgbModeSpec("tai-chi", "Tai-Chi (Kraken)", 2, 2, supports_speed=True, supports_direction=True),
    RgbModeSpec("water-cooler", "Su Soğutma (Kraken)", 2, 2, supports_speed=True),
    RgbModeSpec("loading", "Yükleme Halkası (Kraken)", 1, 1, supports_speed=True),
    RgbModeSpec("wings", "Kanatlar (Kraken)", 1, 1, supports_speed=True),
    RgbModeSpec("candle", "Mum Işığı", 1, 1, supports_speed=False),
    RgbModeSpec("starry-night", "Yıldızlı Gece", 1, 1, supports_speed=True),
    RgbModeSpec("off", "Kapalı", 0, 0, supports_speed=False),
)

RGB_MODE_MAP: Dict[str, RgbModeSpec] = {m.key: m for m in RGB_MODES}

DYNAMIC_THERMAL_MODES = ("liquid-temp", "cpu-temp", "gpu-temp")

KRAKEN_MAX_SUPER_FIXED_LEDS = 8
KRAKEN_LOGO_MAX_SUPER_FIXED_LEDS = 1
SMART_MAX_SUPER_FIXED_LEDS = 40

# Kraken-only effects not supported on Smart Device V2
KRAKEN_ONLY_MODES = {"tai-chi", "water-cooler", "loading", "wings"}

# Modes safely supported by Kraken X2/X3 single-LED `logo` channel in liquidctl
KRAKEN_LOGO_SUPPORTED_MODES = {
    "liquid-temp",
    "cpu-temp",
    "gpu-temp",
    "fixed",
    "super-fixed",
    "breathing",
    "super-breathing",
    "fading",
    "pulse",
    "spectrum-wave",
    "off",
}

KRAKEN_RGB_CHANNELS: Tuple[Tuple[str, str], ...] = (
    ("sync", "Kraken Tümü (Halka + Logo)"),
    ("ring", "Kraken Halka (Ring)"),
    ("logo", "Kraken Logo"),
)

SMART_RGB_CHANNELS: Tuple[Tuple[str, str], ...] = (
    ("sync", "Smart Device V2 Tümü (LED 1 + LED 2)"),
    ("led1", "Smart Device V2 — LED Kanal 1"),
    ("led2", "Smart Device V2 — LED Kanal 2"),
)


def normalize_hex_color(color: str, fallback: str = "00d4ff") -> str:
    """Normalize a hex color string to lowercase 6-char hex without `#`."""
    cleaned = str(color or "").strip().lstrip("#").lower()
    if HEX_COLOR_RE.match(cleaned):
        return cleaned
    return fallback


def scale_hex_brightness(hex_color: str, brightness_pct: int) -> str:
    """Scale an RGB hex color by brightness percentage (0..100)."""
    clean = normalize_hex_color(hex_color)
    factor = max(0.0, min(1.0, float(brightness_pct) / 100.0))
    r = int(round(int(clean[0:2], 16) * factor))
    g = int(round(int(clean[2:4], 16) * factor))
    b = int(round(int(clean[4:6], 16) * factor))
    return f"{r:02x}{g:02x}{b:02x}"


def rgb_color_distance(hex_a: str, hex_b: str) -> int:
    """Manhattan RGB distance (0..765) used to filter negligible thermal RGB shifts."""
    a = normalize_hex_color(hex_a)
    b = normalize_hex_color(hex_b)
    return (
        abs(int(a[0:2], 16) - int(b[0:2], 16))
        + abs(int(a[2:4], 16) - int(b[2:4], 16))
        + abs(int(a[4:6], 16) - int(b[4:6], 16))
    )


def temp_to_hex_color(
    temp_c: float | None,
    source: str = "liquid",
    brightness_pct: int = 100,
) -> str:
    """Map liquid, CPU, or GPU temperature (°C) smoothly to a vivid thermal status color."""
    if temp_c is None:
        return scale_hex_brightness("38bdf8", brightness_pct)

    if source == "cpu":
        stops: Tuple[Tuple[float, Tuple[int, int, int]], ...] = (
            (40.0, (0, 212, 255)),
            (55.0, (16, 185, 129)),
            (72.0, (245, 158, 11)),
            (85.0, (255, 17, 0)),
        )
    elif source == "gpu":
        stops = (
            (40.0, (0, 212, 255)),
            (55.0, (16, 185, 129)),
            (72.0, (245, 158, 11)),
            (83.0, (255, 17, 0)),
        )
    else:
        stops = (
            (25.0, (0, 212, 255)),
            (30.0, (16, 185, 129)),
            (35.0, (245, 158, 11)),
            (40.0, (255, 17, 0)),
        )

    if temp_c <= stops[0][0]:
        r, g, b = stops[0][1]
    elif temp_c >= stops[-1][0]:
        r, g, b = stops[-1][1]
    else:
        r, g, b = stops[-1][1]
        for i in range(len(stops) - 1):
            t0, c0 = stops[i]
            t1, c1 = stops[i + 1]
            if t0 <= temp_c <= t1:
                ratio = (temp_c - t0) / (t1 - t0)
                r = int(round(c0[0] + ratio * (c1[0] - c0[0])))
                g = int(round(c0[1] + ratio * (c1[1] - c0[1])))
                b = int(round(c0[2] + ratio * (c1[2] - c0[2])))
                break

    return scale_hex_brightness(f"{r:02x}{g:02x}{b:02x}", brightness_pct)


def liquid_temp_to_hex_color(temp_c: float | None, brightness_pct: int = 100) -> str:
    """Backward-compatible liquid temperature color helper."""
    return temp_to_hex_color(temp_c, source="liquid", brightness_pct=brightness_pct)


def build_gradient_colors(start_hex: str, end_hex: str, count: int) -> List[str]:
    """Generate `count` smoothly interpolated hex colors for Per-LED painting."""
    n = max(1, min(40, int(count)))
    s = normalize_hex_color(start_hex)
    e = normalize_hex_color(end_hex)
    sr, sg, sb = int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    er, eg, eb = int(e[0:2], 16), int(e[2:4], 16), int(e[4:6], 16)
    if n == 1:
        return [s]
    out: List[str] = []
    for i in range(n):
        t = i / (n - 1)
        r = int(round(sr + t * (er - sr)))
        g = int(round(sg + t * (eg - sg)))
        b = int(round(sb + t * (eb - sb)))
        out.append(f"{r:02x}{g:02x}{b:02x}")
    return out


def build_rainbow_colors(count: int) -> List[str]:
    """Generate `count` evenly spaced rainbow hex colors for Per-LED painting."""
    import colorsys

    n = max(1, min(40, int(count)))
    out: List[str] = []
    for i in range(n):
        r, g, b = colorsys.hsv_to_rgb(i / max(1, n), 0.92, 1.0)
        out.append(f"{int(r * 255):02x}{int(g * 255):02x}{int(b * 255):02x}")
    return out


@dataclass
class RgbChannelConfig:
    """Configuration for a single RGB channel (ring, logo, led1, led2, or sync)."""

    mode: str = "fixed"
    colors: List[str] = field(default_factory=lambda: ["00d4ff"])
    speed: str = "normal"
    direction: str = "forward"
    brightness: int = 100

    def sanitized(
        self,
        allow_kraken_only: bool = True,
        is_kraken_logo: bool = False,
    ) -> "RgbChannelConfig":
        mode = self.mode if self.mode in RGB_MODE_MAP else "fixed"
        if not allow_kraken_only and mode in KRAKEN_ONLY_MODES:
            mode = "breathing"
        if is_kraken_logo and mode not in KRAKEN_LOGO_SUPPORTED_MODES:
            # Map unsupported multi-LED ring effects cleanly onto safe single-LED logo equivalents
            if "rainbow" in mode:
                mode = "spectrum-wave"
            elif mode in ("candle", "starry-night"):
                mode = "pulse"
            else:
                mode = "breathing"
        spec = RGB_MODE_MAP[mode]

        speed = self.speed if self.speed in VALID_RGB_SPEEDS else "normal"
        direction = self.direction if self.direction in VALID_RGB_DIRECTIONS else "forward"
        brightness = max(10, min(100, int(round(self.brightness))))

        max_colors = spec.max_colors
        if mode == "super-fixed":
            if is_kraken_logo:
                max_colors = KRAKEN_LOGO_MAX_SUPER_FIXED_LEDS
            else:
                max_colors = KRAKEN_MAX_SUPER_FIXED_LEDS if allow_kraken_only else SMART_MAX_SUPER_FIXED_LEDS

        norm_colors = [normalize_hex_color(c) for c in (self.colors or []) if c]
        if max_colors == 0:
            norm_colors = []
        else:
            if not norm_colors:
                norm_colors = ["00d4ff"]
            while len(norm_colors) < spec.min_colors:
                norm_colors.append("7c3aed" if len(norm_colors) % 2 == 1 else "00d4ff")
            norm_colors = norm_colors[:max_colors]

        return RgbChannelConfig(
            mode=mode,
            colors=norm_colors,
            speed=speed,
            direction=direction,
            brightness=brightness,
        )

    def scaled_colors(self) -> List[str]:
        return [scale_hex_brightness(c, self.brightness) for c in self.colors]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "mode": self.mode,
            "colors": list(self.colors),
            "speed": self.speed,
            "direction": self.direction,
            "brightness": self.brightness,
        }

    @classmethod
    def from_dict(
        cls,
        data: Dict[str, Any],
        allow_kraken_only: bool = True,
        is_kraken_logo: bool = False,
    ) -> "RgbChannelConfig":
        if not isinstance(data, dict):
            return cls().sanitized(allow_kraken_only=allow_kraken_only, is_kraken_logo=is_kraken_logo)
        raw_colors = data.get("colors")
        colors = list(raw_colors) if isinstance(raw_colors, (list, tuple)) else ["00d4ff"]
        raw_bright = data.get("brightness", 100)
        try:
            brightness = int(round(float(raw_bright))) if raw_bright is not None else 100
        except (ValueError, TypeError):
            brightness = 100
        return cls(
            mode=str(data.get("mode") or "fixed"),
            colors=colors,
            speed=str(data.get("speed") or "normal"),
            direction=str(data.get("direction") or "forward"),
            brightness=brightness,
        ).sanitized(allow_kraken_only=allow_kraken_only, is_kraken_logo=is_kraken_logo)


@dataclass
class RgbLightingConfig:
    """Complete lighting configuration for NZXT Kraken X & Smart Device V2."""

    enabled: bool = True
    emergency_red_alert: bool = True
    kraken_sync: bool = False
    kraken_ring: RgbChannelConfig = field(
        default_factory=lambda: RgbChannelConfig(
            mode="liquid-temp", colors=["00d4ff"], speed="normal", direction="forward", brightness=100
        )
    )
    kraken_logo: RgbChannelConfig = field(
        default_factory=lambda: RgbChannelConfig(
            mode="fixed", colors=["e2e8f0"], speed="normal", direction="forward", brightness=90
        )
    )
    smart_sync: bool = True
    smart_led1: RgbChannelConfig = field(
        default_factory=lambda: RgbChannelConfig(
            mode="liquid-temp", colors=["00d4ff"], speed="normal", direction="forward", brightness=100
        )
    )
    smart_led2: RgbChannelConfig = field(
        default_factory=lambda: RgbChannelConfig(
            mode="liquid-temp", colors=["00d4ff"], speed="normal", direction="forward", brightness=100
        )
    )

    def sanitized(self) -> "RgbLightingConfig":
        return RgbLightingConfig(
            enabled=bool(self.enabled),
            emergency_red_alert=bool(self.emergency_red_alert),
            kraken_sync=bool(self.kraken_sync),
            kraken_ring=self.kraken_ring.sanitized(allow_kraken_only=True, is_kraken_logo=False),
            kraken_logo=self.kraken_logo.sanitized(allow_kraken_only=True, is_kraken_logo=True),
            smart_sync=bool(self.smart_sync),
            smart_led1=self.smart_led1.sanitized(allow_kraken_only=False),
            smart_led2=self.smart_led2.sanitized(allow_kraken_only=False),
        )

    def has_dynamic_thermal_channel(self) -> bool:
        if not self.enabled:
            return False
        channels = [self.kraken_ring, self.smart_led1]
        if not self.kraken_sync:
            channels.append(self.kraken_logo)
        if not self.smart_sync:
            channels.append(self.smart_led2)
        return any(ch.mode in DYNAMIC_THERMAL_MODES for ch in channels)

    def to_dict(self) -> Dict[str, Any]:
        clean = self.sanitized()
        return {
            "enabled": clean.enabled,
            "emergency_red_alert": clean.emergency_red_alert,
            "kraken_sync": clean.kraken_sync,
            "kraken_ring": clean.kraken_ring.to_dict(),
            "kraken_logo": clean.kraken_logo.to_dict(),
            "smart_sync": clean.smart_sync,
            "smart_led1": clean.smart_led1.to_dict(),
            "smart_led2": clean.smart_led2.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "RgbLightingConfig":
        if not isinstance(data, dict):
            return cls().sanitized()
        defaults = cls()
        return cls(
            enabled=bool(data.get("enabled", defaults.enabled)),
            emergency_red_alert=bool(data.get("emergency_red_alert", defaults.emergency_red_alert)),
            kraken_sync=bool(data.get("kraken_sync", defaults.kraken_sync)),
            kraken_ring=RgbChannelConfig.from_dict(
                data.get("kraken_ring", defaults.kraken_ring.to_dict()), allow_kraken_only=True
            ),
            kraken_logo=RgbChannelConfig.from_dict(
                data.get("kraken_logo", defaults.kraken_logo.to_dict()),
                allow_kraken_only=True,
                is_kraken_logo=True,
            ),
            smart_sync=bool(data.get("smart_sync", defaults.smart_sync)),
            smart_led1=RgbChannelConfig.from_dict(
                data.get("smart_led1", defaults.smart_led1.to_dict()), allow_kraken_only=False
            ),
            smart_led2=RgbChannelConfig.from_dict(
                data.get("smart_led2", defaults.smart_led2.to_dict()), allow_kraken_only=False
            ),
        ).sanitized()


# One-click RGB theme presets
RGB_PRESETS: Dict[str, Tuple[str, RgbLightingConfig]] = {
    "thermal": (
        "Sıvı Sıcaklığı (Canlı)",
        RgbLightingConfig(
            enabled=True,
            emergency_red_alert=True,
            kraken_sync=False,
            kraken_ring=RgbChannelConfig(mode="liquid-temp", colors=["00d4ff"], brightness=100),
            kraken_logo=RgbChannelConfig(mode="fixed", colors=["f8fafc"], brightness=90),
            smart_sync=True,
            smart_led1=RgbChannelConfig(mode="liquid-temp", colors=["00d4ff"], brightness=100),
            smart_led2=RgbChannelConfig(mode="liquid-temp", colors=["00d4ff"], brightness=100),
        ),
    ),
    "cyberpunk": (
        "Cyberpunk Neon",
        RgbLightingConfig(
            enabled=True,
            emergency_red_alert=True,
            kraken_sync=False,
            kraken_ring=RgbChannelConfig(
                mode="moving-alternating-4", colors=["ff0088", "00f0ff"], speed="normal", direction="forward"
            ),
            kraken_logo=RgbChannelConfig(mode="breathing", colors=["a855f7", "00f0ff"], speed="slower"),
            smart_sync=False,
            smart_led1=RgbChannelConfig(
                mode="fading", colors=["ff0088", "7c3aed", "00f0ff"], speed="normal"
            ),
            smart_led2=RgbChannelConfig(
                mode="pulse", colors=["00f0ff", "ff0088"], speed="slower"
            ),
        ),
    ),
    "arctic": (
        "Buz Mavisi",
        RgbLightingConfig(
            enabled=True,
            emergency_red_alert=True,
            kraken_sync=False,
            kraken_ring=RgbChannelConfig(mode="water-cooler", colors=["0284c7", "e0f2fe"], speed="slower"),
            kraken_logo=RgbChannelConfig(mode="fixed", colors=["ffffff"], brightness=95),
            smart_sync=True,
            smart_led1=RgbChannelConfig(mode="breathing", colors=["0284c7", "38bdf8", "e0f2fe"], speed="slower"),
            smart_led2=RgbChannelConfig(mode="breathing", colors=["0284c7", "38bdf8", "e0f2fe"], speed="slower"),
        ),
    ),
    "rainbow": (
        "Gökkuşağı Akışı",
        RgbLightingConfig(
            enabled=True,
            emergency_red_alert=True,
            kraken_sync=True,
            kraken_ring=RgbChannelConfig(mode="rainbow-flow", colors=[], speed="normal", direction="forward"),
            kraken_logo=RgbChannelConfig(mode="rainbow-flow", colors=[], speed="normal", direction="forward"),
            smart_sync=True,
            smart_led1=RgbChannelConfig(mode="spectrum-wave", colors=[], speed="normal", direction="forward"),
            smart_led2=RgbChannelConfig(mode="spectrum-wave", colors=[], speed="normal", direction="forward"),
        ),
    ),
    "crimson": (
        "Kırmızı Performans",
        RgbLightingConfig(
            enabled=True,
            emergency_red_alert=True,
            kraken_sync=False,
            kraken_ring=RgbChannelConfig(mode="tai-chi", colors=["dc2626", "fb923c"], speed="faster"),
            kraken_logo=RgbChannelConfig(mode="pulse", colors=["ef4444"], speed="normal"),
            smart_sync=True,
            smart_led1=RgbChannelConfig(mode="breathing", colors=["dc2626", "7f1d1d"], speed="normal"),
            smart_led2=RgbChannelConfig(mode="breathing", colors=["dc2626", "7f1d1d"], speed="normal"),
        ),
    ),
    "stealth": (
        "Karanlık (Kapalı)",
        RgbLightingConfig(
            enabled=False,
            emergency_red_alert=True,
            kraken_sync=True,
            kraken_ring=RgbChannelConfig(mode="off", colors=[]),
            kraken_logo=RgbChannelConfig(mode="off", colors=[]),
            smart_sync=True,
            smart_led1=RgbChannelConfig(mode="off", colors=[]),
            smart_led2=RgbChannelConfig(mode="off", colors=[]),
        ),
    ),
}
