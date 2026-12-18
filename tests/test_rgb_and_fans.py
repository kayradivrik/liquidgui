"""Unit tests for detailed RGB lighting, thermal RGB, and per-channel fan/pump control."""

import tempfile
import unittest
from pathlib import Path

from nzxt_control.config import ControlConfig, FanChannelConfig, load_config, save_config
from nzxt_control.daemon import CoolingDaemon
from nzxt_control.liquidctl_client import LiquidctlClient, MockLiquidctlClient
from nzxt_control.rgb import (
    RGB_PRESETS,
    RgbChannelConfig,
    RgbLightingConfig,
    build_gradient_colors,
    build_rainbow_colors,
    liquid_temp_to_hex_color,
    scale_hex_brightness,
    temp_to_hex_color,
)
from nzxt_control.safety import MAX_DUTY, MIN_FAN_DUTY, MIN_PUMP_DUTY
from nzxt_control.sensors import SystemTemps


class TestRgbAndPerChannelFans(unittest.TestCase):
    def test_thermal_color_mapping_and_brightness_scaling(self) -> None:
        self.assertEqual(liquid_temp_to_hex_color(24.0), "00d4ff")
        self.assertEqual(liquid_temp_to_hex_color(30.0), "10b981")
        self.assertEqual(liquid_temp_to_hex_color(35.0), "f59e0b")
        self.assertEqual(liquid_temp_to_hex_color(41.0), "ff1100")
        self.assertEqual(scale_hex_brightness("ffffff", 50), "808080")

    def test_rgb_sanitization_blocks_kraken_only_modes_on_smart_device(self) -> None:
        ch = RgbChannelConfig(mode="tai-chi", colors=["#FF00AA"], speed="faster", direction="backward")
        # On Kraken: tai-chi allowed, padded to min 2 colors
        k_clean = ch.sanitized(allow_kraken_only=True)
        self.assertEqual(k_clean.mode, "tai-chi")
        self.assertEqual(len(k_clean.colors), 2)
        self.assertEqual(k_clean.colors[0], "ff00aa")

        # On Smart Device V2: tai-chi falls back to breathing
        s_clean = ch.sanitized(allow_kraken_only=False)
        self.assertEqual(s_clean.mode, "breathing")

    def test_liquidctl_rgb_command_args_generation(self) -> None:
        client = LiquidctlClient(binary="liquidctl")

        args_wave = client._build_color_args(
            "Smart Device V2",
            "led1",
            RgbChannelConfig(mode="spectrum-wave", speed="faster", direction="backward"),
            allow_kraken_only=False,
        )
        self.assertEqual(
            args_wave,
            [
                "--match",
                "Smart Device V2",
                "set",
                "led1",
                "color",
                "spectrum-wave",
                "--speed",
                "faster",
                "--direction",
                "backward",
            ],
        )

        args_thermal = client._build_color_args(
            "Kraken",
            "ring",
            RgbChannelConfig(mode="liquid-temp", brightness=100),
            liquid_temp_c=40.0,
            allow_kraken_only=True,
        )
        self.assertEqual(
            args_thermal,
            ["--match", "Kraken", "set", "ring", "color", "fixed", "ff1100"],
        )

    def test_config_roundtrip_preserves_rgb_and_per_channel_fans(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg = ControlConfig()
            cfg.pump_mode = "fixed"
            cfg.pump_fixed_duty = 20  # Must be clamped up to MIN_PUMP_DUTY (40%)
            cfg.smart_device_per_channel = True
            cfg.fan_channels["fan1"] = FanChannelConfig(label="Ön Radyatör", mode="fixed", fixed_duty=10)
            cfg.fan_channels["fan2"] = FanChannelConfig(label="Üst Egzoz", mode="curve", offset_pct=15)
            cfg.rgb = RGB_PRESETS["cyberpunk"][1]
            save_config(cfg, cfg_path)

            loaded = load_config(cfg_path)
            self.assertEqual(loaded.pump_mode, "fixed")
            self.assertEqual(loaded.pump_fixed_duty, MIN_PUMP_DUTY)
            self.assertTrue(loaded.smart_device_per_channel)
            self.assertEqual(loaded.fan_channels["fan1"].fixed_duty, MIN_FAN_DUTY)
            self.assertEqual(loaded.fan_channels["fan1"].label, "Ön Radyatör")
            self.assertEqual(loaded.fan_channels["fan2"].offset_pct, 15)
            self.assertEqual(loaded.rgb.kraken_ring.mode, "moving-alternating-4")
            self.assertEqual(loaded.rgb.smart_led1.mode, "fading")

    def test_daemon_per_channel_fans_and_emergency_red_rgb_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            state_path = Path(tmp) / "state.json"

            cfg = ControlConfig()
            cfg.apply_profile("balanced")
            cfg.smart_device_per_channel = True
            cfg.fan_channels["fan1"] = FanChannelConfig(label="Rad", mode="fixed", fixed_duty=75)
            cfg.fan_channels["fan2"] = FanChannelConfig(label="Top", mode="curve", offset_pct=10)
            cfg.fan_channels["fan3"] = FanChannelConfig(label="Rear", mode="curve", offset_pct=-15)
            cfg.rgb = RgbLightingConfig(
                enabled=True,
                emergency_red_alert=True,
                kraken_sync=False,
                kraken_ring=RgbChannelConfig(mode="liquid-temp", brightness=100),
                kraken_logo=RgbChannelConfig(mode="fixed", colors=["ffffff"]),
                smart_sync=True,
                smart_led1=RgbChannelConfig(mode="liquid-temp", brightness=100),
            )
            save_config(cfg, cfg_path)

            client = MockLiquidctlClient()
            client.set_simulated_liquid_temp(30.0)  # Balanced fan curve at 30°C = 45%

            daemon = CoolingDaemon(
                config_path=cfg_path,
                state_path=state_path,
                client=client,
                initialize_on_start=False,
                sys_temps_reader=lambda: SystemTemps(cpu_temp_c=48.0),
                kernel_warnings_reader=lambda: [],
            )

            # Normal tick: independent fan duties + emerald thermal RGB (30°C -> #10b981)
            daemon.tick()
            self.assertEqual(client._channel_duties["fan1"], 75)
            self.assertEqual(client._channel_duties["fan2"], 55)  # 45 + 10
            self.assertEqual(client._channel_duties["fan3"], 30)  # max(30, 45 - 15)
            self.assertIn("10b981", client._applied_rgb["kraken:ring"])
            self.assertIn("ffffff", client._applied_rgb["kraken:logo"])
            self.assertIn("10b981", client._applied_rgb["smart:sync"])

            # Overheat > 40°C: ALL fans 100% + emergency RED (#ff0000) across both devices!
            client.set_simulated_liquid_temp(41.0)
            daemon.tick()
            self.assertEqual(client._channel_duties["fan1"], MAX_DUTY)
            self.assertEqual(client._channel_duties["fan2"], MAX_DUTY)
            self.assertEqual(client._channel_duties["fan3"], MAX_DUTY)
            self.assertIn("ff0000", client._applied_rgb["kraken:sync"])
            self.assertIn("ff0000", client._applied_rgb["smart:sync"])

            # Recovery <= 38°C: restores normal RGB lighting automatically
            client.set_simulated_liquid_temp(30.0)
            daemon.tick()
            self.assertFalse(daemon.failsafe.emergency_active)
            self.assertIn("ffffff", client._applied_rgb["kraken:logo"])

    def test_fixed_pump_mode_flashes_hardware_40c_failsafe_curve(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            state_path = Path(tmp) / "state.json"

            cfg = ControlConfig()
            cfg.pump_mode = "fixed"
            cfg.pump_fixed_duty = 55
            save_config(cfg, cfg_path)

            client = MockLiquidctlClient()
            client.set_simulated_liquid_temp(32.0)
            daemon = CoolingDaemon(
                config_path=cfg_path,
                state_path=state_path,
                client=client,
                initialize_on_start=False,
                sys_temps_reader=lambda: SystemTemps(cpu_temp_c=45.0),
                kernel_warnings_reader=lambda: [],
            )
            daemon.tick()
            # Hardware firmware curve must hold 55% up to 38°C AND enforce 100% at 40°C
            self.assertEqual(client._pump_curve, [(20, 55), (38, 55), (40, 100)])

    def test_40_led_per_led_and_cpu_gpu_thermal_rgb(self) -> None:
        # Smart Device V2 supports up to 40 individual LED colors; Kraken Ring caps at 8
        grad40 = build_gradient_colors("00d4ff", "ff0088", 40)
        self.assertEqual(len(grad40), 40)
        self.assertEqual(grad40[0], "00d4ff")
        self.assertEqual(grad40[-1], "ff0088")

        rain16 = build_rainbow_colors(16)
        self.assertEqual(len(rain16), 16)

        smart_ch = RgbChannelConfig(mode="super-fixed", colors=grad40).sanitized(allow_kraken_only=False)
        kraken_ch = RgbChannelConfig(mode="super-fixed", colors=grad40).sanitized(allow_kraken_only=True)
        self.assertEqual(len(smart_ch.colors), 40)
        self.assertEqual(len(kraken_ch.colors), 8)

        # CPU and GPU thermal color ranges
        self.assertEqual(temp_to_hex_color(40.0, "cpu"), "00d4ff")
        self.assertEqual(temp_to_hex_color(85.0, "cpu"), "ff1100")
        self.assertEqual(temp_to_hex_color(83.0, "gpu"), "ff1100")

        client = LiquidctlClient(binary="liquidctl")
        args_cpu = client._build_color_args(
            "Kraken", "ring", RgbChannelConfig(mode="cpu-temp"), cpu_temp_c=85.0, allow_kraken_only=True
        )
        args_gpu = client._build_color_args(
            "Smart Device V2", "led1", RgbChannelConfig(mode="gpu-temp"), gpu_temp_c=40.0, allow_kraken_only=False
        )
        self.assertEqual(args_cpu, ["--match", "Kraken", "set", "ring", "color", "fixed", "ff1100"])
        self.assertEqual(args_gpu, ["--match", "Smart Device V2", "set", "led1", "color", "fixed", "00d4ff"])


if __name__ == "__main__":
    unittest.main()
