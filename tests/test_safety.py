"""Unit tests for safety limits, curve interpolation, and >40°C emergency failsafe."""

import unittest

from nzxt_control.safety import (
    FailsafeState,
    MAX_DUTY,
    MIN_FAN_DUTY,
    MIN_PUMP_DUTY,
    TemperatureSmoother,
    clamp_fan_duty,
    clamp_pump_duty,
    compute_target_duties,
    interpolate_curve,
    sanitize_curve,
    should_apply_fan_duty,
)


class TestSafetyConstraints(unittest.TestCase):
    def test_clamp_never_allows_zero(self) -> None:
        self.assertEqual(clamp_pump_duty(0), MIN_PUMP_DUTY)
        self.assertEqual(clamp_pump_duty(-10), MIN_PUMP_DUTY)
        self.assertEqual(clamp_pump_duty(150), MAX_DUTY)

        self.assertEqual(clamp_fan_duty(0), MIN_FAN_DUTY)
        self.assertEqual(clamp_fan_duty(10), MIN_FAN_DUTY)
        self.assertEqual(clamp_fan_duty(120), MAX_DUTY)

    def test_sanitize_curve_enforces_floor_monotonicity_and_emergency(self) -> None:
        unsafe = [(25, 0), (35, 80), (30, 50), (38, 40), (40, 20)]
        cleaned = sanitize_curve(unsafe, min_duty=MIN_PUMP_DUTY)

        # Every duty must be >= 40%
        self.assertTrue(all(d >= MIN_PUMP_DUTY for _, d in cleaned))
        # Must be strictly sorted by temperature and monotonic non-decreasing in duty
        temps = [t for t, _ in cleaned]
        duties = [d for _, d in cleaned]
        self.assertEqual(temps, sorted(temps))
        self.assertEqual(duties, sorted(duties))
        # 40°C must be 100%
        self.assertEqual(dict(cleaned)[40], MAX_DUTY)

    def test_interpolate_curve_linear_and_bounds(self) -> None:
        curve = [(25, 40), (35, 80), (40, 100)]
        self.assertEqual(interpolate_curve(20.0, curve, MIN_PUMP_DUTY), 40)
        self.assertEqual(interpolate_curve(30.0, curve, MIN_PUMP_DUTY), 60)
        self.assertEqual(interpolate_curve(40.1, curve, MIN_PUMP_DUTY), 100)

    def test_emergency_failsafe_triggers_above_40_and_uses_hysteresis(self) -> None:
        state = FailsafeState()
        pump_curve = [(25, 45), (30, 55), (35, 70), (40, 100)]
        fan_curve = [(25, 30), (30, 40), (35, 60), (40, 100)]

        # Normal operation
        p, f, emerg = compute_target_duties(32.0, pump_curve, fan_curve, state)
        self.assertFalse(emerg)
        self.assertGreaterEqual(p, MIN_PUMP_DUTY)
        self.assertGreaterEqual(f, MIN_FAN_DUTY)

        # Above 40.0°C -> immediate 100% emergency
        p, f, emerg = compute_target_duties(40.2, pump_curve, fan_curve, state)
        self.assertTrue(emerg)
        self.assertEqual((p, f), (100, 100))

        # Still in hysteresis band (39.0°C > 38.0°C) -> stays 100%
        p, f, emerg = compute_target_duties(39.0, pump_curve, fan_curve, state)
        self.assertTrue(emerg)
        self.assertEqual((p, f), (100, 100))

        # Drops to <= 38.0°C -> recovers cleanly
        p, f, emerg = compute_target_duties(37.8, pump_curve, fan_curve, state)
        self.assertFalse(emerg)
        self.assertLess(f, 100)

    def test_missing_temp_sensor_returns_safe_nonzero_fallback(self) -> None:
        p, f, emerg = compute_target_duties(None, [], [])
        self.assertFalse(emerg)
        self.assertGreaterEqual(p, MIN_PUMP_DUTY)
        self.assertGreaterEqual(f, MIN_FAN_DUTY)

    def test_temperature_smoother_prevents_jitter_but_reacts_fast_to_heat_spikes(self) -> None:
        smoother = TemperatureSmoother(window_size=5, fast_rise_delta_c=0.6)
        # Minor jitter around 31.9 - 32.0 should stay smoothly near 31.95
        vals = [smoother.update(t) for t in (31.9, 32.0, 31.9, 32.0, 31.9)]
        self.assertAlmostEqual(vals[-1], 31.94, places=2)

        # Deadband prevents redundant writes for 1% bounce
        self.assertFalse(should_apply_fan_duty(last_applied=50, target_duty=51, emergency=False))
        self.assertTrue(should_apply_fan_duty(last_applied=50, target_duty=52, emergency=False))

        # Genuine heat spike (+3°C) bypasses moving-average lag immediately!
        spike = smoother.update(35.0)
        self.assertEqual(spike, 35.0)

    def test_emergency_overheat_never_delayed_by_smoother(self) -> None:
        state = FailsafeState()
        pump_curve = [(25, 50), (30, 60), (35, 75), (40, 100)]
        fan_curve = [(25, 35), (30, 45), (35, 65), (40, 100)]
        # Even if smoothed temp were still 34°C, raw liquid > 40°C MUST hit 100% immediately!
        p, f, emerg = compute_target_duties(
            liquid_temp_c=40.3,
            pump_curve=pump_curve,
            fan_curve=fan_curve,
            failsafe_state=state,
            smoothed_liquid_temp_c=34.0,
        )
        self.assertTrue(emerg)
        self.assertEqual((p, f), (100, 100))


if __name__ == "__main__":
    unittest.main()
