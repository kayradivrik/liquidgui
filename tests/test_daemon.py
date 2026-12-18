"""Unit tests for the background cooling daemon & emergency failsafe."""

import tempfile
import time
import unittest
from pathlib import Path

from nzxt_control.config import ControlConfig, save_config
from nzxt_control.daemon import CoolingDaemon, SAFE_SHUTDOWN_FAN_DUTY
from nzxt_control.liquidctl_client import MockLiquidctlClient
from nzxt_control.safety import MAX_DUTY, MIN_FAN_DUTY


class TestCoolingDaemon(unittest.TestCase):
    def test_normal_tick_and_overheat_emergency_and_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg = ControlConfig()
            cfg.apply_profile("balanced")
            save_config(cfg, cfg_path)

            client = MockLiquidctlClient()
            client.set_simulated_liquid_temp(30.0)
            daemon = CoolingDaemon(config_path=cfg_path, client=client, initialize_on_start=False)

            # Normal temperature -> balanced fan duty at 30°C is 45%
            daemon.tick()
            self.assertEqual(client._fan_duty, 45)
            self.assertFalse(daemon.failsafe.emergency_active)

            # Overheat > 40°C -> forced 100% pump & fan
            client.set_simulated_liquid_temp(41.5)
            daemon.tick()
            self.assertTrue(daemon.failsafe.emergency_active)
            self.assertEqual(client._fan_duty, MAX_DUTY)
            self.assertEqual(client._fixed_pump_duty, MAX_DUTY)

            # Recovery <= 38°C -> returns to curve (smoother glides down safely without dropping low)
            client.set_simulated_liquid_temp(35.0)
            daemon.tick()
            self.assertFalse(daemon.failsafe.emergency_active)
            self.assertGreaterEqual(client._fan_duty, 65)
            self.assertLess(client._fan_duty, MAX_DUTY)
            self.assertIsNone(client._fixed_pump_duty)

    def test_config_hot_reload_and_safe_exit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg = ControlConfig()
            cfg.apply_profile("silent")
            save_config(cfg, cfg_path)

            client = MockLiquidctlClient()
            client.set_simulated_liquid_temp(25.0)
            daemon = CoolingDaemon(config_path=cfg_path, client=client, initialize_on_start=False)
            daemon.tick()
            self.assertEqual(client._fan_duty, 30)

            # Update config to performance profile with a newer mtime
            time.sleep(0.02)
            cfg.apply_profile("performance")
            save_config(cfg, cfg_path)

            daemon.tick()
            self.assertEqual(client._fan_duty, 50)

            # Safe shutdown must keep fans at >= SAFE_SHUTDOWN_FAN_DUTY (never 0%)
            daemon.ensure_safe_exit()
            self.assertGreaterEqual(client._fan_duty, max(MIN_FAN_DUTY, SAFE_SHUTDOWN_FAN_DUTY))


if __name__ == "__main__":
    unittest.main()
