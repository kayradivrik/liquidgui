"""Unit tests for liquidctl JSON parsing and safe command generation."""

import json
import unittest
from unittest.mock import patch

from nzxt_control.liquidctl_client import LiquidctlClient, parse_liquidctl_status_json
from nzxt_control.safety import MIN_FAN_DUTY, MIN_PUMP_DUTY

SAMPLE_STATUS_JSON = json.dumps(
    [
        {
            "bus": "hid",
            "address": "/dev/hidraw2",
            "description": "NZXT Kraken X (X53, X63 or X73)",
            "status": [
                {"key": "Liquid temperature", "value": 33.6, "unit": "°C"},
                {"key": "Pump speed", "value": 2210, "unit": "rpm"},
                {"key": "Pump duty", "value": 65, "unit": "%"},
            ],
        },
        {
            "bus": "hid",
            "address": "/dev/hidraw3",
            "description": "NZXT Smart Device V2",
            "status": [
                {"key": "Fan 1 speed", "value": 1020, "unit": "rpm"},
                {"key": "Fan 1 duty", "value": 45, "unit": "%"},
                {"key": "Fan 1 control mode", "value": "PWM", "unit": ""},
                {"key": "Fan 2 speed", "value": 1005, "unit": "rpm"},
                {"key": "Fan 2 duty", "value": 45, "unit": "%"},
                {"key": "Fan 2 control mode", "value": "PWM", "unit": ""},
                {"key": "Noise level", "value": 51.0, "unit": "dB"},
            ],
        },
    ]
)


class TestLiquidctlClient(unittest.TestCase):
    def test_parse_valid_kraken_and_smart_device(self) -> None:
        snap = parse_liquidctl_status_json(SAMPLE_STATUS_JSON)
        self.assertTrue(snap.ok)
        self.assertIsNone(snap.error)
        self.assertEqual(snap.warnings, [])

        assert snap.kraken is not None
        self.assertEqual(snap.kraken.liquid_temp_c, 33.6)
        self.assertEqual(snap.kraken.pump_rpm, 2210)
        self.assertEqual(snap.kraken.pump_duty_pct, 65)
        self.assertFalse(snap.kraken.has_direct_fan)

        assert snap.smart_device is not None
        self.assertEqual(len(snap.smart_device.fans), 2)
        self.assertEqual(snap.smart_device.fans[0].name, "Fan 1")
        self.assertEqual(snap.smart_device.fans[0].rpm, 1020)
        self.assertEqual(snap.smart_device.fans[0].duty_pct, 45)
        self.assertEqual(snap.smart_device.fans[0].control_mode, "PWM")

    def test_parse_invalid_json_does_not_crash(self) -> None:
        snap = parse_liquidctl_status_json("{not valid json")
        self.assertFalse(snap.ok)
        self.assertIsNotNone(snap.error)

    def test_parse_empty_device_list_sets_clear_error(self) -> None:
        snap = parse_liquidctl_status_json("[]")
        self.assertFalse(snap.ok)
        self.assertIsNotNone(snap.error)
        self.assertIn("cihaz bulunamadı", snap.error.lower())

    def test_missing_liquidctl_binary_returns_error_snapshot(self) -> None:
        client = LiquidctlClient(binary="/nonexistent/liquidctl")
        snap = client.get_status()
        self.assertFalse(snap.ok)
        self.assertIsNotNone(snap.error)
        self.assertIn("liquidctl", snap.error.lower())

    def test_commands_strictly_enforce_minimum_safe_duties(self) -> None:
        client = LiquidctlClient(binary="liquidctl")
        recorded_cmds: list[list[str]] = []

        def fake_run(args):
            recorded_cmds.append(list(args))
            return 0, "", ""

        with patch.object(client, "_run", side_effect=fake_run):
            client.set_kraken_pump_fixed(0)
            client.set_smart_device_fan_duty(0)
            client.set_kraken_pump_curve([(25, 0), (40, 10)])

        self.assertEqual(
            recorded_cmds[0],
            ["--match", "Kraken", "set", "pump", "speed", str(MIN_PUMP_DUTY)],
        )
        self.assertEqual(
            recorded_cmds[1],
            ["--match", "Smart Device V2", "set", "sync", "speed", str(MIN_FAN_DUTY)],
        )
        # Curve command must clamp 25°C -> 40% and 40°C -> 100%
        self.assertEqual(
            recorded_cmds[2],
            ["--match", "Kraken", "set", "pump", "speed", "25", "40", "40", "100"],
        )


if __name__ == "__main__":
    unittest.main()
