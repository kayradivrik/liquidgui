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

    def test_hostile_null_fields_never_crash_config_or_state(self) -> None:
        from nzxt_control.state import DaemonState

        hostile_configs = [
            {"active_profile": None, "pump_fixed_duty": None, "poll_interval_sec": None, "emergency_temp_c": None},
            {"custom_profiles": None, "fan_channels": None, "rgb": None, "automation": None},
            {"pump_curve": "bad", "fan_curve": None, "pump_fixed_duty": "NaN"},
            {"automation": {"night_start_hour": None, "prewarn_temp_c": "abc", "game_processes": None, "app_sync_rules": None}},
            {"rgb": {"kraken_ring": {"brightness": None, "colors": None, "mode": None}}},
        ]
        for hc in hostile_configs:
            cfg = ControlConfig.from_dict(hc)
            self.assertGreaterEqual(cfg.pump_fixed_duty, MIN_PUMP_DUTY)
            self.assertLessEqual(cfg.emergency_temp_c, 40.0)
            self.assertIsInstance(cfg.to_dict(), dict)

        st = DaemonState.from_dict(
            {"daemon_pid": None, "updated_at": None, "poll_interval_sec": None, "snapshot": None, "system_temps": None}
        )
        self.assertIsInstance(st.to_dict(), dict)


if __name__ == "__main__":
    unittest.main()
