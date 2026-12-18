"""Unit tests for configuration persistence, profiles, and sanitization."""

import tempfile
import unittest
from pathlib import Path

from nzxt_control.config import ControlConfig, load_config, save_config
from nzxt_control.safety import MAX_DUTY, MIN_FAN_DUTY, MIN_PUMP_DUTY


class TestConfig(unittest.TestCase):
    def test_save_and_load_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_file = Path(tmp) / "config.json"
            cfg = ControlConfig()
            cfg.apply_profile("performance")
            save_config(cfg, cfg_file)

            loaded = load_config(cfg_file)
            self.assertEqual(loaded.active_profile, "performance")
            self.assertEqual(loaded.pump_curve, cfg.pump_curve)
            self.assertEqual(loaded.fan_curve, cfg.fan_curve)

    def test_corrupt_or_unsafe_json_is_sanitized(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_file = Path(tmp) / "config.json"
            cfg_file.write_text(
                '{"active_profile": "custom", "pump_curve": [[25, 0], [40, 10]], "fan_curve": [[25, 0], [40, 0]]}',
                encoding="utf-8",
            )
            loaded = load_config(cfg_file)
            self.assertTrue(all(d >= MIN_PUMP_DUTY for _, d in loaded.pump_curve))
            self.assertTrue(all(d >= MIN_FAN_DUTY for _, d in loaded.fan_curve))
            self.assertEqual(dict(loaded.pump_curve)[40], MAX_DUTY)
            self.assertEqual(dict(loaded.fan_curve)[40], MAX_DUTY)

            cfg_file.write_text("{corrupt", encoding="utf-8")
            fallback = load_config(cfg_file)
            self.assertEqual(fallback.active_profile, "balanced")


if __name__ == "__main__":
    unittest.main()
