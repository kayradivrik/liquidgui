"""Safety constraints, curve interpolation, and emergency overheat failsafe."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Deque, Iterable, List, Sequence, Tuple

# Hard safety limits: pump and fans are NEVER allowed to drop to 0%.
MIN_PUMP_DUTY: int = 40
MIN_FAN_DUTY: int = 30
MAX_DUTY: int = 100

# Emergency thermal failsafe: above 40.0°C liquid temp, force 100% pump & fans.
EMERGENCY_LIQUID_TEMP_C: float = 40.0
EMERGENCY_RECOVERY_TEMP_C: float = 38.0

# Secondary failsafe thresholds when Kraken sensor is missing or failing.
BLIND_FLIGHT_ERROR_THRESHOLD: int = 3
BLIND_FLIGHT_FAN_DUTY: int = 90
CPU_FALLBACK_TEMP_HIGH_C: float = 85.0
CPU_FALLBACK_TEMP_MID_C: float = 75.0
DUTY_DEADBAND_PCT: int = 2
TEMP_SMOOTHING_WINDOW: int = 5
FAST_RISE_DELTA_C: float = 0.6

# Reasonable bounds for curve temperature points.
MIN_CURVE_TEMP_C: int = 20
MAX_CURVE_TEMP_C: int = 60

CurvePoint = Tuple[int, int]  # (temperature_c, duty_percent)


def clamp_duty(duty: int | float, minimum: int, maximum: int = MAX_DUTY) -> int:
    """Clamp a duty percentage into [minimum, maximum]."""
    rounded = int(round(duty))
    return max(minimum, min(maximum, rounded))


def clamp_pump_duty(duty: int | float) -> int:
    """Ensure pump duty never drops below MIN_PUMP_DUTY (40%)."""
    return clamp_duty(duty, MIN_PUMP_DUTY, MAX_DUTY)


def clamp_fan_duty(duty: int | float) -> int:
    """Ensure fan duty never drops below MIN_FAN_DUTY (30%)."""
    return clamp_duty(duty, MIN_FAN_DUTY, MAX_DUTY)


def sanitize_curve(
    points: Iterable[Sequence[int | float]],
    min_duty: int,
    enforce_emergency_point: bool = True,
) -> List[CurvePoint]:
    """Validate, sort, deduplicate, and enforce safety bounds on a curve.

    Guarantees:
    - Every point has duty >= min_duty and <= 100.
    - Points are sorted by ascending temperature and monotonic non-decreasing in duty.
    - At >= EMERGENCY_LIQUID_TEMP_C (40°C), duty is always 100% if enforce_emergency_point is True.
    """
    by_temp: dict[int, int] = {}
    for pt in points:
        if len(pt) != 2:
            continue
        temp = max(MIN_CURVE_TEMP_C, min(MAX_CURVE_TEMP_C, int(round(pt[0]))))
        duty = clamp_duty(pt[1], min_duty, MAX_DUTY)
        # Keep the higher (safer) duty if duplicate temperatures exist.
        if temp in by_temp:
            by_temp[temp] = max(by_temp[temp], duty)
        else:
            by_temp[temp] = duty

    if not by_temp:
        by_temp = {
            25: min_duty,
            30: clamp_duty(min_duty + 15, min_duty),
            35: clamp_duty(min_duty + 35, min_duty),
            int(EMERGENCY_LIQUID_TEMP_C): MAX_DUTY,
        }

    if enforce_emergency_point:
        emergency_t = int(EMERGENCY_LIQUID_TEMP_C)
        by_temp[emergency_t] = MAX_DUTY
        for t in list(by_temp.keys()):
            if t >= emergency_t:
                by_temp[t] = MAX_DUTY

    sorted_points = sorted(by_temp.items(), key=lambda item: item[0])

    # Enforce monotonic non-decreasing duties so curves never dip at higher temperatures.
    monotonic: List[CurvePoint] = []
    running_max = min_duty
    for temp, duty in sorted_points:
        safe_duty = max(running_max, duty)
        running_max = safe_duty
        monotonic.append((temp, safe_duty))

    return monotonic


def interpolate_curve(
    temp_c: float,
    curve: Sequence[CurvePoint],
    min_duty: int,
) -> int:
    """Linearly interpolate duty percentage for a given liquid temperature."""
    safe_curve = sanitize_curve(curve, min_duty=min_duty)
    if temp_c > EMERGENCY_LIQUID_TEMP_C:
        return MAX_DUTY

    first_t, first_d = safe_curve[0]
    if temp_c <= first_t:
        return clamp_duty(first_d, min_duty)

    last_t, last_d = safe_curve[-1]
    if temp_c >= last_t:
        return clamp_duty(last_d, min_duty)

    for i in range(len(safe_curve) - 1):
        t0, d0 = safe_curve[i]
        t1, d1 = safe_curve[i + 1]
        if t0 <= temp_c <= t1:
            if t1 == t0:
                return clamp_duty(max(d0, d1), min_duty)
            ratio = (temp_c - t0) / (t1 - t0)
            duty = d0 + ratio * (d1 - d0)
            return clamp_duty(duty, min_duty)

    return clamp_duty(last_d, min_duty)


@dataclass
class FailsafeState:
    """Tracks emergency thermal override state with hysteresis."""

    emergency_active: bool = False
    trigger_temp_c: float = EMERGENCY_LIQUID_TEMP_C
    recovery_temp_c: float = EMERGENCY_RECOVERY_TEMP_C

    def evaluate(self, liquid_temp_c: float | None) -> bool:
        """Update and return whether emergency 100% override is active.

        If liquid temperature is > 40.0°C, emergency mode activates immediately.
        It remains active until liquid temperature drops to <= 38.0°C to prevent
        rapid fan/pump oscillation around the threshold.
        """
        if liquid_temp_c is None:
            # Sensor unavailable: do not silently drop speeds; keep previous state.
            return self.emergency_active

        if liquid_temp_c > self.trigger_temp_c:
            self.emergency_active = True
        elif self.emergency_active and liquid_temp_c <= self.recovery_temp_c:
            self.emergency_active = False

        return self.emergency_active


def is_pump_stalled(pump_rpm: int | None) -> bool:
    """Return True if the Kraken reports a valid reading of 0 RPM (pump stopped/unplugged)."""
    return pump_rpm is not None and pump_rpm <= 0


def compute_cpu_fallback_fan_duty(cpu_temp_c: float | None, base_duty: int = 55) -> Tuple[int, bool]:
    """Secondary safety net when Kraken liquid temp is unavailable.

    Returns (fan_duty, cpu_emergency_active).
    - CPU >= 85°C -> 100% fan emergency
    - CPU 75°C..85°C -> linear ramp 75%..100%
    - Otherwise -> safe non-zero base_duty (>= MIN_FAN_DUTY)
    """
    if cpu_temp_c is None:
        return clamp_fan_duty(base_duty), False

    if cpu_temp_c >= CPU_FALLBACK_TEMP_HIGH_C:
        return MAX_DUTY, True

    if cpu_temp_c >= CPU_FALLBACK_TEMP_MID_C:
        ratio = (cpu_temp_c - CPU_FALLBACK_TEMP_MID_C) / (
            CPU_FALLBACK_TEMP_HIGH_C - CPU_FALLBACK_TEMP_MID_C
        )
        ramped = 75.0 + ratio * (MAX_DUTY - 75.0)
        return clamp_fan_duty(ramped), False

    return clamp_fan_duty(base_duty), False


class TemperatureSmoother:
    """Safety-first moving average filter to prevent fan hunting without delaying heat spikes.

    Hardware-health guarantees:
    - Smooths minor +/-0.1..0.5°C jitter via a rolling moving average so fans don't hunt
      and Smart Device V2 USB writes drop by ~95%.
    - Asymmetric fast-rise protection: if raw temperature rises sharply (> 0.6°C above
      the moving average), immediately returns the higher raw temperature so cooling
      ramps UP with zero thermal lag.
    - Never used to delay >40°C emergency triggers (those always inspect raw temperature).
    """

    def __init__(
        self,
        window_size: int = TEMP_SMOOTHING_WINDOW,
        fast_rise_delta_c: float = FAST_RISE_DELTA_C,
    ) -> None:
        self.window_size = max(1, int(window_size))
        self.fast_rise_delta_c = float(fast_rise_delta_c)
        self._samples: Deque[float] = deque(maxlen=self.window_size)

    def reset(self) -> None:
        """Clear sample history (e.g., after suspend/resume or sensor recovery)."""
        self._samples.clear()

    def update(self, raw_temp_c: float | None) -> float | None:
        if raw_temp_c is None:
            return None

        self._samples.append(float(raw_temp_c))
        avg = sum(self._samples) / len(self._samples)

        # Fast-rise thermal safety: never lag behind a genuine heat spike
        if raw_temp_c - avg >= self.fast_rise_delta_c:
            return round(raw_temp_c, 2)

        return round(avg, 2)


def should_apply_fan_duty(
    last_applied: int | None,
    target_duty: int,
    emergency: bool = False,
    deadband_pct: int = DUTY_DEADBAND_PCT,
) -> bool:
    """Prevent redundant USB HID writes from minor 0.1°C temperature jitter."""
    if last_applied is None:
        return True
    if emergency:
        return last_applied != MAX_DUTY
    if target_duty == MAX_DUTY and last_applied != MAX_DUTY:
        return True
    return abs(target_duty - last_applied) >= deadband_pct


def compute_target_duties(
    liquid_temp_c: float | None,
    pump_curve: Sequence[CurvePoint],
    fan_curve: Sequence[CurvePoint],
    failsafe_state: FailsafeState | None = None,
    cpu_temp_c: float | None = None,
    pump_rpm: int | None = None,
    smoothed_liquid_temp_c: float | None = None,
) -> Tuple[int, int, bool]:
    """Compute safe (pump_duty, fan_duty, emergency_active) for current telemetry.

    Safety hierarchy:
    1. Pump stall (0 RPM) -> immediate 100% emergency.
    2. RAW liquid temp > 40.0°C (with 38.0°C hysteresis) -> immediate 100% emergency
       (NEVER delayed by moving average!).
    3. Missing liquid temp -> secondary CPU failsafe (>= 85°C -> 100% fans; else safe >= 50%).
    4. Normal mode -> monotonic interpolated curve using smoothed liquid temp (if provided)
       clamped strictly above MIN_PUMP_DUTY / MIN_FAN_DUTY.
    """
    if is_pump_stalled(pump_rpm):
        return MAX_DUTY, MAX_DUTY, True

    # Always evaluate emergency threshold on RAW instantaneous liquid temperature!
    emergency = (
        failsafe_state.evaluate(liquid_temp_c)
        if failsafe_state is not None
        else (liquid_temp_c is not None and liquid_temp_c > EMERGENCY_LIQUID_TEMP_C)
    )

    if emergency:
        return MAX_DUTY, MAX_DUTY, True

    if liquid_temp_c is None:
        fan_duty, cpu_emerg = compute_cpu_fallback_fan_duty(cpu_temp_c, base_duty=50)
        pump_duty = MAX_DUTY if cpu_emerg else clamp_pump_duty(60)
        return pump_duty, fan_duty, cpu_emerg

    curve_temp = smoothed_liquid_temp_c if smoothed_liquid_temp_c is not None else liquid_temp_c
    pump_duty = interpolate_curve(curve_temp, pump_curve, min_duty=MIN_PUMP_DUTY)
    fan_duty = interpolate_curve(curve_temp, fan_curve, min_duty=MIN_FAN_DUTY)
    return pump_duty, fan_duty, False
