"""Headless background controller, hardware health watchdog & automation daemon for systemd.

Single-writer architecture:
1. Owns USB HID communication with NZXT Kraken X & Smart Device V2.
2. Publishes live telemetry, health score, events & automation status to `/run/nzxt-control/state.json`.
3. Sends systemd `READY=1` and `WATCHDOG=1` heartbeats (`WatchdogSec=30`).
4. Recovers automatically after suspend/resume (`SIGUSR1` + wall-clock jump detection).
5. Hardware health & multi-layer failsafes:
   - Liquid temp > 40°C -> 100% pump & fans + red RGB + audible/desktop alarm
   - Pump stall (0 RPM) -> immediate 100% emergency + critical alert
   - >= 3 consecutive sensor errors -> exponential-backoff re-init + blind-flight 90%-100% fans
   - Missing liquid sensor -> CPU temp (>= 85°C -> 100%) secondary safety net
   - Fan stall (0 RPM on spinning channel) -> +25% compensation on remaining fans + critical alert
   - Fast heat spike (dT/dt >= 2°C/min) -> +15% proactive pre-cooling
   - GPU >= 83°C -> >= 75%-80% case fan thermal floor
   - Stuck sensor detection -> automatic USB re-init recovery
6. Smart automation:
   - Auto GameMode (Process Watcher) -> temporary Performance profile + Smart DND
   - Night quiet/dim schedule (never compromises failsafes)
   - One-click Turbo %100 flush countdown (`command.json` or `SIGUSR2`)
"""

from __future__ import annotations

import argparse
import copy
import logging
import os
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Optional, Sequence

from .automation import AppSyncMatcher, GameDetector, TurboTimer, is_in_night_window
from .config import (
    AppSyncRule,
    BUILTIN_PROFILES,
    ControlConfig,
    PROFILE_LABELS,
    SMART_FAN_CHANNELS,
    load_config,
    resolve_config_path,
    save_config,
)
from .diagnostics import (
    check_liquidctl_version,
    get_kernel_driver_warnings,
    inspect_kernel_drivers,
)
from .health import EventLog, HealthAssessment, HealthMonitor
from .liquidctl_client import HardwareSnapshot, LiquidctlClient, MockLiquidctlClient
from .notifications import NotificationManager
from .rgb import (
    DYNAMIC_THERMAL_MODES,
    RGB_PRESETS,
    RgbLightingConfig,
    rgb_color_distance,
    temp_to_hex_color,
)
from .safety import (
    BLIND_FLIGHT_ERROR_THRESHOLD,
    BLIND_FLIGHT_FAN_DUTY,
    CPU_FALLBACK_TEMP_HIGH_C,
    EMERGENCY_RECOVERY_TEMP_C,
    FailsafeState,
    MAX_DUTY,
    TemperatureSmoother,
    clamp_fan_duty,
    compute_cpu_fallback_fan_duty,
    compute_target_duties,
    is_pump_stalled,
    should_apply_fan_duty,
)
from .sdnotify import SystemdNotifier
from .sensors import SystemTemps, read_system_temps
from .state import (
    DaemonState,
    consume_daemon_command,
    resolve_command_path,
    resolve_state_path,
    write_daemon_state,
)

LOGGER = logging.getLogger("nzxt_control.daemon")

SAFE_SHUTDOWN_FAN_DUTY = 50
RESUME_JUMP_THRESHOLD_SEC = 15.0
THERMAL_RGB_MIN_INTERVAL_SEC = 6.0
THERMAL_RGB_MIN_COLOR_DELTA = 12
EMERGENCY_REINFORCE_INTERVAL_SEC = 30.0
STUCK_SENSOR_REINIT_COOLDOWN_SEC = 600.0
UNSAFE_TEST_LIQUID_TEMP_C = 37.0


class CoolingDaemon:
    """Continuous background controller for NZXT Kraken X and Smart Device V2."""

    def __init__(
        self,
        config_path: Optional[Path] = None,
        client: Optional[LiquidctlClient] = None,
        initialize_on_start: bool = True,
        state_path: Optional[Path] = None,
        command_path: Optional[Path] = None,
        notifier: Optional[SystemdNotifier] = None,
        notifications: Optional[NotificationManager] = None,
        sys_temps_reader: Callable[[], SystemTemps] = read_system_temps,
        kernel_warnings_reader: Callable[[], list[str]] = get_kernel_driver_warnings,
        process_list_reader: Optional[Callable[[], Sequence[str]]] = None,
    ) -> None:
        self.config_path = resolve_config_path(config_path)
        self.state_path = state_path or resolve_state_path()
        self.command_path = command_path or resolve_command_path(self.state_path.parent)
        self.config: ControlConfig = load_config(self.config_path)
        self.client: LiquidctlClient = client or LiquidctlClient(
            kraken_match=self.config.kraken_match,
            smart_device_match=self.config.smart_device_match,
            smart_device_channel=self.config.smart_device_channel,
        )
        self.initialize_on_start = initialize_on_start
        self.notifier = notifier or SystemdNotifier()
        self.notifications = notifications or NotificationManager(cooldown_sec=60.0)
        self._read_sys_temps = sys_temps_reader
        self._read_processes = process_list_reader
        self.kernel_driver_warnings: list[str] = kernel_warnings_reader()

        self.failsafe = FailsafeState(
            trigger_temp_c=self.config.emergency_temp_c,
            recovery_temp_c=min(EMERGENCY_RECOVERY_TEMP_C, self.config.emergency_temp_c - 2.0),
        )
        self.temp_smoother = TemperatureSmoother()
        self.health_monitor = HealthMonitor(
            gpu_boost_temp_c=self.config.automation.gpu_boost_temp_c,
            prewarn_liquid_temp_c=self.config.automation.prewarn_temp_c,
        )
        self.event_log = EventLog(max_entries=200)
        self.app_sync_matcher = AppSyncMatcher(exit_cooldown_sec=20.0)
        self.game_detector = GameDetector(exit_cooldown_sec=30.0)
        self.turbo_timer = TurboTimer()

        self._started_at: float = time.time()
        self._running = False
        self._wake_event = threading.Event()
        self._reload_requested = False
        self._resume_requested = False

        self._last_config_mtime: Optional[float] = self._get_config_mtime()
        self._last_applied_fan_duty: Optional[int] = None
        self._last_channel_duties: dict[str, int] = {}
        self._curve_flashed = False
        self._last_flashed_pump_spec: Optional[tuple] = None
        self._last_flashed_kraken_fan_spec: Optional[tuple] = None
        self._rgb_applied = False
        self._last_thermal_rgb_colors: dict[str, str] = {}
        self._last_thermal_rgb_write_mono: float = 0.0
        self._last_emergency_write_mono: float = 0.0
        self._last_stuck_reinit_mono: float = -STUCK_SENSOR_REINIT_COOLDOWN_SEC
        self._last_liquid_temp: Optional[float] = None
        self._was_emergency = False
        self._was_turbo = False
        self._was_app_sync_proc: str = ""
        self._was_game_mode = False
        self._was_night_mode = False
        self._identify_channel: Optional[str] = None
        self._identify_until: float = 0.0
        self._next_reinit_error_count: int = BLIND_FLIGHT_ERROR_THRESHOLD
        self.consecutive_errors: int = 0
        self._last_wall_time: float = time.time()
        self._last_mono_time: float = time.monotonic()

        self.event_log.add("INFO", "system", f"Servis başlatıldı (profil={self.config.active_profile}).")

    def _get_config_mtime(self) -> Optional[float]:
        try:
            return self.config_path.stat().st_mtime
        except OSError:
            return None

    def request_reload(self, *_args: object) -> None:
        self._reload_requested = True
        self._wake_event.set()

    def request_resume(self, *_args: object) -> None:
        self._resume_requested = True
        self._wake_event.set()

    def request_turbo_toggle(self, *_args: object) -> None:
        if self.turbo_timer.is_active():
            self.turbo_timer.cancel()
        else:
            self.turbo_timer.activate(300.0)
        self._wake_event.set()

    def stop(self, *_args: object) -> None:
        self._running = False
        self._wake_event.set()

    def _process_pending_command(self) -> None:
        cmd = consume_daemon_command(self.command_path)
        if not cmd:
            return
        action = str(cmd.get("action", "")).lower()
        payload = cmd.get("payload") or {}
        if action == "turbo":
            dur = float(payload.get("duration_sec", 300))
            self.turbo_timer.activate(dur)
            self.event_log.add("INFO", "turbo", f"Turbo %100 modu başlatıldı ({int(dur)} sn).")
        elif action == "cancel_turbo":
            self.turbo_timer.cancel()
            self.event_log.add("INFO", "turbo", "Turbo %100 modu iptal edildi.")
        elif action == "reinit_usb":
            self.event_log.add("WARNING", "usb", "Kullanıcı isteğiyle USB cihazlar yeniden başlatılıyor.")
            self.handle_resume()
        elif action == "identify_fan":
            ch = str(payload.get("channel", "")).lower()
            dur = max(2.0, min(15.0, float(payload.get("duration_sec", 5.0))))
            if ch in SMART_FAN_CHANNELS:
                if self._was_emergency or self.turbo_timer.is_active():
                    self.event_log.add(
                        "WARNING", "fan", "Acil durum veya Turbo aktifken fan tanıma güvenlik nedeniyle engellendi."
                    )
                elif self._last_liquid_temp is not None and self._last_liquid_temp >= UNSAFE_TEST_LIQUID_TEMP_C:
                    self.event_log.add(
                        "WARNING",
                        "fan",
                        f"Sıvı sıcaklığı yüksek ({self._last_liquid_temp:.1f}°C) — fan tanıma ertelendi.",
                    )
                else:
                    self._identify_channel = ch
                    self._identify_until = time.monotonic() + dur
                    self._last_channel_duties.clear()
                    self._last_applied_fan_duty = None
                    self.event_log.add("INFO", "fan", f"Fan tanıma başladı: {ch.upper()} ({int(dur)}sn @ %85).")
        elif action == "calibrate_fan":
            ch = str(payload.get("channel", "")).lower()
            settle = max(0.0, min(5.0, float(payload.get("settle_sec", 2.0))))
            if ch in SMART_FAN_CHANNELS:
                if self._was_emergency or self.turbo_timer.is_active():
                    self.event_log.add(
                        "WARNING",
                        "calibration",
                        "Acil durum veya Turbo aktifken fan kalibrasyonu güvenlik nedeniyle engellendi.",
                    )
                else:
                    self.notifier.watchdog(f"{ch.upper()} kalibre ediliyor...")
                    res = self.client.calibrate_fan_min_start(
                        ch,
                        settle_sec=settle,
                        heartbeat_cb=self.notifier.watchdog,
                        abort_temp_c=UNSAFE_TEST_LIQUID_TEMP_C,
                    )
                    self.notifier.watchdog(f"{ch.upper()} kalibrasyon tamamlandı")
                    if res.success:
                        self.config.fan_channels[ch].min_duty = res.recommended_min_duty
                        self.config = self.config.sanitized()
                        try:
                            save_config(self.config, self.config_path)
                            self._last_config_mtime = self._get_config_mtime()
                        except OSError:
                            pass
                        self._invalidate_hardware_cache(curves=False, fans=True, rgb=False)
                        self.event_log.add("INFO", "calibration", res.message)
                    else:
                        self.event_log.add("WARNING", "calibration", res.message)

    def reload_config_if_changed(self, force: bool = False) -> bool:
        """Hot-reload JSON config on SIGHUP or file mtime change."""
        current_mtime = self._get_config_mtime()
        if not force and (current_mtime is None or current_mtime == self._last_config_mtime):
            return False

        self._last_config_mtime = current_mtime
        self.notifier.reloading("Yapılandırma yeniden yükleniyor...")
        self.config = load_config(self.config_path)
        self.client.kraken_match = self.config.kraken_match
        self.client.smart_device_match = self.config.smart_device_match
        self.client.smart_device_channel = self.config.smart_device_channel
        self.failsafe.trigger_temp_c = self.config.emergency_temp_c
        self.failsafe.recovery_temp_c = min(
            EMERGENCY_RECOVERY_TEMP_C, self.config.emergency_temp_c - 2.0
        )
        self.health_monitor.gpu_boost_temp_c = self.config.automation.gpu_boost_temp_c
        self.health_monitor.prewarn_liquid_temp_c = self.config.automation.prewarn_temp_c
        self._invalidate_hardware_cache()
        self.notifier.ready(f"Profil güncellendi: {self.config.active_profile}")
        self.event_log.add(
            "INFO", "config", f"Yapılandırma yüklendi (profil={self.config.active_profile})."
        )
        LOGGER.info(
            "Yapılandırma yeniden yüklendi (%s, profil=%s).",
            self.config_path,
            self.config.active_profile,
        )
        return True

    def _invalidate_hardware_cache(
        self,
        curves: bool = True,
        fans: bool = True,
        rgb: bool = True,
        force_reflash_curves: bool = False,
    ) -> None:
        if curves:
            self._curve_flashed = False
            if force_reflash_curves:
                self._last_flashed_pump_spec = None
                self._last_flashed_kraken_fan_spec = None
        if fans:
            self._last_applied_fan_duty = None
            self._last_channel_duties.clear()
        if rgb:
            self._rgb_applied = False
            self._last_thermal_rgb_colors.clear()
            self._last_thermal_rgb_write_mono = 0.0

    def detect_suspend_resume(self, now_wall: Optional[float] = None, now_mono: Optional[float] = None) -> bool:
        """Detect suspend/hibernate resume via wall-clock or monotonic sleep jump."""
        wall = time.time() if now_wall is None else now_wall
        mono = time.monotonic() if now_mono is None else now_mono
        threshold = max(RESUME_JUMP_THRESHOLD_SEC, self.config.poll_interval_sec * 5.0)

        wall_jump = wall - self._last_wall_time
        mono_jump = mono - self._last_mono_time
        self._last_wall_time = wall
        self._last_mono_time = mono

        if self._resume_requested or wall_jump > threshold or mono_jump > threshold:
            self._resume_requested = False
            return True
        return False

    def handle_resume(self) -> None:
        """Re-initialize NZXT USB HID devices and restore curves & RGB after sleep/resume."""
        LOGGER.warning(
            "Uyku/uyanma (suspend/resume) algılandı! Cihazlar yeniden başlatılıyor ve eğriler geri yükleniyor..."
        )
        self.event_log.add("WARNING", "resume", "Uyku/uyanma algılandı — cihazlar yeniden başlatılıyor.")
        init_res = self.client.initialize_all()
        if init_res.success:
            LOGGER.info("Uyanma sonrası cihazlar yeniden başlatıldı.")
        else:
            LOGGER.warning("Uyanma sonrası cihaz başlatma uyarısı: %s", init_res.message)

        self._invalidate_hardware_cache(force_reflash_curves=True)
        self.temp_smoother.reset()
        self.health_monitor.reset_transient_state()
        self.apply_hardware_curves()

    def _effective_curves(
        self,
        app_rule: Optional[AppSyncRule],
        game_active: bool,
        night_active: bool,
    ) -> tuple[str, list, list]:
        """Resolve effective (profile_key, pump_curve, fan_curve) considering App Sync, GameMode & NightMode."""
        if app_rule is not None:
            prof = app_rule.cooling_profile
            if prof in BUILTIN_PROFILES:
                return prof, BUILTIN_PROFILES[prof]["pump_curve"], BUILTIN_PROFILES[prof]["fan_curve"]
            if prof in self.config.custom_profiles:
                pdata = self.config.custom_profiles[prof]
                return prof, pdata["pump_curve"], pdata["fan_curve"]
        if game_active:
            gp = self.config.automation.game_profile
            if gp in BUILTIN_PROFILES:
                return gp, BUILTIN_PROFILES[gp]["pump_curve"], BUILTIN_PROFILES[gp]["fan_curve"]
        if night_active and self.config.automation.night_use_silent_profile:
            return "silent", BUILTIN_PROFILES["silent"]["pump_curve"], BUILTIN_PROFILES["silent"]["fan_curve"]
        return self.config.active_profile, self.config.pump_curve, self.config.fan_curve

    def _effective_rgb(
        self,
        app_rule: Optional[AppSyncRule],
        night_active: bool,
    ) -> RgbLightingConfig:
        """Apply App Sync RGB theme or Night dimming/off while keeping emergency red alert intact."""
        if app_rule is not None and app_rule.rgb_preset in RGB_PRESETS:
            rgb = copy.deepcopy(RGB_PRESETS[app_rule.rgb_preset][1].sanitized())
            rgb.emergency_red_alert = self.config.rgb.emergency_red_alert
            return rgb

        rgb = copy.deepcopy(self.config.rgb.sanitized())
        if not night_active:
            return rgb
        if self.config.automation.night_turn_off_rgb:
            rgb.enabled = False
            return rgb
        dim = self.config.automation.night_dim_rgb_pct
        for ch in (rgb.kraken_ring, rgb.kraken_logo, rgb.smart_led1, rgb.smart_led2):
            ch.brightness = min(ch.brightness, dim)
        return rgb

    def apply_hardware_curves(
        self,
        has_kraken_direct_fan: bool = False,
        pump_curve: Optional[list] = None,
        fan_curve: Optional[list] = None,
        force_curve_mode: bool = False,
    ) -> None:
        """Flash Kraken pump curve (or safe hybrid fixed curve >=40%) ONLY if changed to avoid USB/MCU churn."""
        p_curve = pump_curve if pump_curve is not None else self.config.pump_curve
        f_curve = fan_curve if fan_curve is not None else self.config.fan_curve

        if self.config.pump_mode == "fixed" and not force_curve_mode:
            # Protective hybrid firmware curve: holds exact fixed duty up to 38°C,
            # yet Kraken's own microcontroller still forces 100% at 40°C even if OS freezes!
            d = self.config.pump_fixed_duty
            target_pump_curve = [(20, d), (38, d), (40, MAX_DUTY)]
            log_desc = f"korumalı sabit pompa hızı: %{d} (40°C -> %100 failsafe)"
        else:
            target_pump_curve = list(p_curve)
            log_desc = f"pompa eğrisi: {target_pump_curve}"

        pump_spec = tuple((int(t), int(d)) for t, d in target_pump_curve)
        if pump_spec == self._last_flashed_pump_spec:
            self._curve_flashed = True
        else:
            res = self.client.set_kraken_pump_curve(target_pump_curve)
            if res.success:
                self._curve_flashed = True
                self._last_flashed_pump_spec = pump_spec
                LOGGER.info("Kraken %s donanıma yazıldı.", log_desc)
            else:
                LOGGER.warning("Kraken pompa eğrisi yazılamadı: %s", res.message)

        if has_kraken_direct_fan:
            fan_spec = tuple((int(t), int(d)) for t, d in f_curve)
            if fan_spec != self._last_flashed_kraken_fan_spec:
                fan_res = self.client.set_kraken_direct_fan_curve(f_curve)
                if fan_res.success:
                    self._last_flashed_kraken_fan_spec = fan_spec
                else:
                    LOGGER.warning("Kraken dahili fan eğrisi yazılamadı: %s", fan_res.message)

    def _sync_rgb(
        self,
        rgb_cfg: RgbLightingConfig,
        liquid_temp: Optional[float],
        cpu_temp: Optional[float],
        gpu_temp: Optional[float],
        emergency: bool,
    ) -> None:
        """Apply RGB lighting on startup/reload/resume, emergency red alert, or rate-limited thermal shifts."""
        if emergency:
            if not self._was_emergency and rgb_cfg.emergency_red_alert:
                self.client.apply_rgb_lighting(
                    rgb_cfg,
                    liquid_temp_c=liquid_temp,
                    cpu_temp_c=cpu_temp,
                    gpu_temp_c=gpu_temp,
                    emergency=True,
                )
                self._rgb_applied = False
                self._last_thermal_rgb_colors.clear()
            return

        liq_b = round(liquid_temp * 2.0) / 2.0 if liquid_temp is not None else None
        # Coarser 4°C quantization for CPU/GPU prevents rapid game-load RGB USB flooding & LED flicker
        cpu_b = round(cpu_temp / 4.0) * 4.0 if cpu_temp is not None else None
        gpu_b = round(gpu_temp / 4.0) * 4.0 if gpu_temp is not None else None

        clean = rgb_cfg.sanitized()
        kw = dict(liquid_temp_c=liq_b, cpu_temp_c=cpu_b, gpu_temp_c=gpu_b)

        def _target_hex(mode: str, bright: int) -> str:
            if mode == "cpu-temp":
                return temp_to_hex_color(cpu_b, "cpu", bright)
            if mode == "gpu-temp":
                return temp_to_hex_color(gpu_b, "gpu", bright)
            return temp_to_hex_color(liq_b, "liquid", bright)

        if not self._rgb_applied:
            self.client.apply_rgb_lighting(clean, emergency=False, **kw)
            self._rgb_applied = True
            self._last_thermal_rgb_write_mono = time.monotonic()
            for name, ch_cfg in (
                ("k_ring", clean.kraken_ring),
                ("k_logo", clean.kraken_logo),
                ("s_led1", clean.smart_led1),
                ("s_led2", clean.smart_led2),
            ):
                if ch_cfg.mode in DYNAMIC_THERMAL_MODES:
                    self._last_thermal_rgb_colors[name] = _target_hex(ch_cfg.mode, ch_cfg.brightness)
            return

        if not clean.has_dynamic_thermal_channel():
            return

        now_m = time.monotonic()
        if (now_m - self._last_thermal_rgb_write_mono) < THERMAL_RGB_MIN_INTERVAL_SEC:
            return

        def _needs_update(slot: str, ch_cfg: object) -> bool:
            mode = getattr(ch_cfg, "mode", "")
            if mode not in DYNAMIC_THERMAL_MODES:
                return False
            new_hex = _target_hex(mode, getattr(ch_cfg, "brightness", 100))
            old_hex = self._last_thermal_rgb_colors.get(slot)
            if old_hex is None or rgb_color_distance(old_hex, new_hex) >= THERMAL_RGB_MIN_COLOR_DELTA:
                self._last_thermal_rgb_colors[slot] = new_hex
                return True
            return False

        wrote_any = False
        if clean.kraken_sync and clean.kraken_ring.mode in DYNAMIC_THERMAL_MODES:
            if _needs_update("k_ring", clean.kraken_ring):
                self.client.set_kraken_color("sync", clean.kraken_ring, **kw)
                wrote_any = True
        else:
            if _needs_update("k_ring", clean.kraken_ring):
                self.client.set_kraken_color("ring", clean.kraken_ring, **kw)
                wrote_any = True
            if _needs_update("k_logo", clean.kraken_logo):
                self.client.set_kraken_color("logo", clean.kraken_logo, **kw)
                wrote_any = True

        if clean.smart_sync and clean.smart_led1.mode in DYNAMIC_THERMAL_MODES:
            if _needs_update("s_led1", clean.smart_led1):
                self.client.set_smart_device_color("sync", clean.smart_led1, **kw)
                wrote_any = True
        else:
            if _needs_update("s_led1", clean.smart_led1):
                self.client.set_smart_device_color("led1", clean.smart_led1, **kw)
                wrote_any = True
            if _needs_update("s_led2", clean.smart_led2):
                self.client.set_smart_device_color("led2", clean.smart_led2, **kw)
                wrote_any = True

        if wrote_any:
            self._last_thermal_rgb_write_mono = now_m

    def _publish_state(
        self,
        snapshot: HardwareSnapshot,
        sys_temps: SystemTemps,
        effective_profile: str,
        emergency_active: bool,
        emergency_reason: str,
        pump_stall_detected: bool,
        blind_flight_active: bool,
        target_pump_duty: Optional[int],
        target_fan_duty: Optional[int],
        game_mode_active: bool,
        active_game_name: str,
        night_mode_active: bool,
        turbo_remaining_sec: int,
        health: HealthAssessment,
    ) -> DaemonState:
        state = DaemonState(
            daemon_pid=os.getpid(),
            daemon_started_at=self._started_at,
            updated_at=time.time(),
            poll_interval_sec=self.config.poll_interval_sec,
            config_path=str(self.config_path),
            active_profile=effective_profile,
            emergency_active=emergency_active,
            emergency_reason=emergency_reason,
            pump_stall_detected=pump_stall_detected,
            blind_flight_active=blind_flight_active,
            consecutive_errors=self.consecutive_errors,
            target_pump_duty=target_pump_duty,
            target_fan_duty=target_fan_duty,
            game_mode_active=game_mode_active,
            active_game_name=active_game_name,
            night_mode_active=night_mode_active,
            turbo_remaining_sec=turbo_remaining_sec,
            health_score=health.score,
            health_status_label=health.status_label,
            health_issues=list(health.issues),
            fan_stall_channels=list(health.fan_stall_channels),
            liquid_rate_c_per_min=health.liquid_rate_c_per_min,
            recent_events=[e.to_dict() for e in self.event_log.recent(40)],
            kernel_driver_warnings=list(self.kernel_driver_warnings),
            snapshot=snapshot,
            system_temps=sys_temps,
        )
        write_daemon_state(state, self.state_path)

        liquid_txt = (
            f"{snapshot.kraken.liquid_temp_c:.1f}°C"
            if snapshot.kraken and snapshot.kraken.liquid_temp_c is not None
            else "N/A"
        )
        fan_txt = f"%{target_fan_duty}" if target_fan_duty is not None else "N/A"
        profile_txt = PROFILE_LABELS.get(effective_profile, effective_profile)
        if emergency_active:
            wd_status = f"ACİL ({emergency_reason}) | Sıvı: {liquid_txt} | Fan: {fan_txt}"
        elif turbo_remaining_sec > 0:
            wd_status = f"TURBO ({turbo_remaining_sec}s) | Sıvı: {liquid_txt} | Fan: %100"
        else:
            wd_status = f"Sıvı: {liquid_txt} | Fan: {fan_txt} | Profil: {profile_txt} | Sağlık: %{health.score}"
        self.notifier.watchdog(wd_status)
        return state

    def tick(self) -> DaemonState:
        """Execute one full control, health analysis, automation, and state-publishing cycle."""
        self._process_pending_command()

        if self._reload_requested:
            self._reload_requested = False
            self.reload_config_if_changed(force=True)
        else:
            self.reload_config_if_changed(force=False)

        if self.detect_suspend_resume():
            self.handle_resume()

        # Automation modes: App Sync (highest priority), GameMode, NightMode, Turbo %100
        auto = self.config.automation
        running_procs = self._read_processes() if self._read_processes is not None else None

        matched_app_rule = self.app_sync_matcher.evaluate(
            rules=auto.app_sync_rules,
            running_processes=running_procs,
        )
        matched_app_proc = matched_app_rule.process_name if isinstance(matched_app_rule, AppSyncRule) else ""
        if matched_app_proc != self._was_app_sync_proc:
            self._was_app_sync_proc = matched_app_proc
            self._invalidate_hardware_cache()
            if isinstance(matched_app_rule, AppSyncRule):
                self.event_log.add(
                    "INFO",
                    "appsync",
                    f"App Sync aktif ({matched_app_rule.process_name}) -> profil={matched_app_rule.cooling_profile}"
                    + (f", RGB={matched_app_rule.rgb_preset}" if matched_app_rule.rgb_preset else ""),
                )
            else:
                self.event_log.add("INFO", "appsync", "App Sync sona erdi — varsayılan profile dönüldü.")

        game_active, game_name = self.game_detector.evaluate(
            enabled=auto.game_mode_enabled and matched_app_rule is None,
            watched_processes=auto.game_processes,
            running_processes=running_procs,
        )
        if game_active != self._was_game_mode:
            self._was_game_mode = game_active
            self._invalidate_hardware_cache()
            if game_active:
                self.event_log.add("INFO", "gamemode", f"Oyun Modu aktif ({game_name}) → {auto.game_profile}.")
                self.notifications.send_info(
                    "gamemode_on",
                    "NZXT Oyun Modu Aktif",
                    f"{game_name} algılandı. Soğutma '{PROFILE_LABELS.get(auto.game_profile, auto.game_profile)}' profiline geçti.",
                    dnd_active=auto.smart_dnd,
                )
            else:
                self.event_log.add("INFO", "gamemode", "Oyun kapandı — normal profile dönüldü.")

        active_app_or_game = bool(matched_app_rule is not None or game_active)
        active_app_label = matched_app_proc or game_name

        night_active = (
            auto.night_mode_enabled
            and not active_app_or_game
            and is_in_night_window(auto.night_start_hour, auto.night_end_hour)
        )
        if night_active != self._was_night_mode:
            self._was_night_mode = night_active
            self._invalidate_hardware_cache()
            self.event_log.add(
                "INFO",
                "night",
                "Gece Modu aktif (sessiz/kısık RGB)." if night_active else "Gece Modu sona erdi.",
            )

        turbo_rem = self.turbo_timer.remaining_sec()
        app_rule_typed = matched_app_rule if isinstance(matched_app_rule, AppSyncRule) else None
        effective_profile, eff_pump_curve, eff_fan_curve = self._effective_curves(
            app_rule_typed, game_active, night_active
        )
        eff_rgb = self._effective_rgb(app_rule_typed, night_active)

        sys_temps = self._read_sys_temps()
        snapshot = self.client.get_status()

        # --- Failure / Blind-Flight Path with Exponential Backoff Re-Init ---
        if snapshot.error:
            self.consecutive_errors += 1
            LOGGER.warning(
                "Durum okunamadı (ardışık hata #%d): %s",
                self.consecutive_errors,
                snapshot.error,
            )

            blind_flight = self.consecutive_errors >= BLIND_FLIGHT_ERROR_THRESHOLD
            target_fan: Optional[int] = self._last_applied_fan_duty
            emergency_reason = ""

            if blind_flight:
                if self.consecutive_errors >= self._next_reinit_error_count:
                    LOGGER.warning(
                        "%d ardışık hata: `liquidctl initialize all` ile kurtarma deneniyor...",
                        self.consecutive_errors,
                    )
                    self.event_log.add(
                        "WARNING", "usb", f"{self.consecutive_errors} ardışık hata — USB re-init deneniyor."
                    )
                    self.client.initialize_all()
                    # Exponential backoff: 3, 6, 12, 24, capped at +30 ticks
                    step = min(30, max(BLIND_FLIGHT_ERROR_THRESHOLD, self.consecutive_errors))
                    self._next_reinit_error_count = self.consecutive_errors + step

                cpu_fan, cpu_emerg = compute_cpu_fallback_fan_duty(
                    sys_temps.cpu_temp_c, base_duty=BLIND_FLIGHT_FAN_DUTY
                )
                target_fan = max(BLIND_FLIGHT_FAN_DUTY, cpu_fan)
                emergency_reason = (
                    f"Kör uçuş koruması: {self.consecutive_errors} ardışık sensör hatası"
                    + (
                        f" + yüksek CPU ({sys_temps.cpu_temp_c:.1f}°C)"
                        if cpu_emerg and sys_temps.cpu_temp_c is not None
                        else ""
                    )
                )
                if self._last_applied_fan_duty != target_fan:
                    res = self.client.set_smart_device_fan_duty(target_fan, channel="sync")
                    if res.success:
                        self._last_applied_fan_duty = target_fan
                self.notifications.send_critical(
                    "blind_flight",
                    "NZXT Sensör Hatası — Kör Uçuş Koruması Aktif",
                    f"Cihazlar {self.consecutive_errors} kez okunamadı. Fanlar güvenli %{target_fan} hızına alındı.",
                    sound_enabled=auto.sound_alerts,
                )

            health = self.health_monitor.evaluate(
                snapshot, sys_temps, fan_duty_pct=target_fan, kernel_warnings=self.kernel_driver_warnings
            )
            return self._publish_state(
                snapshot=snapshot,
                sys_temps=sys_temps,
                effective_profile=effective_profile,
                emergency_active=blind_flight,
                emergency_reason=emergency_reason,
                pump_stall_detected=False,
                blind_flight_active=blind_flight,
                target_pump_duty=MAX_DUTY if blind_flight else None,
                target_fan_duty=target_fan,
                game_mode_active=active_app_or_game,
                active_game_name=active_app_label,
                night_mode_active=night_active,
                turbo_remaining_sec=turbo_rem,
                health=health,
            )

        # --- Healthy Read Path ---
        if self.consecutive_errors > 0:
            LOGGER.info("Cihaz iletişimi normale döndü (%d hatadan sonra).", self.consecutive_errors)
            self.event_log.add("INFO", "usb", f"USB iletişimi geri geldi ({self.consecutive_errors} hatadan sonra).")
            self.consecutive_errors = 0
            self._next_reinit_error_count = BLIND_FLIGHT_ERROR_THRESHOLD
            self._invalidate_hardware_cache()
            self.temp_smoother.reset()

        liquid_temp = snapshot.kraken.liquid_temp_c if snapshot.kraken else None
        self._last_liquid_temp = liquid_temp
        smoothed_liquid = self.temp_smoother.update(liquid_temp)
        pump_rpm = snapshot.kraken.pump_rpm if snapshot.kraken else None
        has_kraken_fan = bool(snapshot.kraken and snapshot.kraken.has_direct_fan)
        pump_stalled = is_pump_stalled(pump_rpm)

        # Evaluate deep hardware health (dT/dt, fan stall, pump degradation, GPU thermal floor, stuck sensor)
        health = self.health_monitor.evaluate(
            snapshot,
            sys_temps,
            fan_duty_pct=self._last_applied_fan_duty,
            kernel_warnings=self.kernel_driver_warnings,
        )

        # Auto self-heal if liquid sensor appears genuinely stuck (rate-limited to once per 10 min)
        if health.stuck_sensor:
            now_mono = time.monotonic()
            if (now_mono - self._last_stuck_reinit_mono) >= STUCK_SENSOR_REINIT_COOLDOWN_SEC:
                self._last_stuck_reinit_mono = now_mono
                self.event_log.add("WARNING", "sensor", "Donmuş sıvı sensörü şüphesi — USB yeniden başlatılıyor.")
                self.handle_resume()

        # Fan stall or pump degradation critical alerts
        if health.fan_stall_channels:
            stalled_str = ", ".join(health.fan_stall_channels)
            self.event_log.add("CRITICAL", "fan", f"Fan durma algılandı ({stalled_str}) — diğer fanlar +%25 telafi.")
            self.notifications.send_critical(
                "fan_stall",
                f"UYARI: NZXT {stalled_str} Durdu (0 RPM)!",
                f"{stalled_str} dönmüyor! Diğer fanlar telafi için hızlandırıldı.",
                sound_enabled=auto.sound_alerts,
            )

        if health.pump_degraded:
            self.notifications.send_critical(
                "pump_degraded",
                "UYARI: Kraken Pompa Devri Düşük!",
                "Pompa yüksek görevde beklenenden düşük RPM veriyor. Güç/hava kabarcığı kontrolü önerilir.",
                sound_enabled=False,
            )

        pump_duty, fan_duty, emergency = compute_target_duties(
            liquid_temp_c=liquid_temp,
            pump_curve=eff_pump_curve,
            fan_curve=eff_fan_curve,
            failsafe_state=self.failsafe,
            cpu_temp_c=sys_temps.cpu_temp_c,
            pump_rpm=pump_rpm,
            smoothed_liquid_temp_c=smoothed_liquid,
        )

        # Apply proactive health boosts (dT/dt pre-cooling, fan stall compensation, GPU >= 83°C floor)
        if not emergency:
            if health.recommended_fan_boost_pct > 0:
                fan_duty = clamp_fan_duty(fan_duty + health.recommended_fan_boost_pct)
            if health.gpu_fan_floor_pct > 0:
                fan_duty = max(fan_duty, health.gpu_fan_floor_pct)

        # Determine clear emergency reason if active
        emergency_reason = ""
        if pump_stalled:
            emergency_reason = "KRİTİK: Pompa 0 RPM (durmuş/bağlantı kopuk)!"
        elif emergency and liquid_temp is not None and liquid_temp > self.failsafe.trigger_temp_c:
            emergency_reason = (
                f"Sıvı sıcaklığı {liquid_temp:.1f}°C (>{self.failsafe.trigger_temp_c:.0f}°C)"
            )
        elif emergency and liquid_temp is None and sys_temps.cpu_temp_c is not None and sys_temps.cpu_temp_c >= CPU_FALLBACK_TEMP_HIGH_C:
            emergency_reason = (
                f"Kraken sensörü yok + yüksek CPU ({sys_temps.cpu_temp_c:.1f}°C >= {CPU_FALLBACK_TEMP_HIGH_C:.0f}°C)"
            )
        elif emergency:
            emergency_reason = "Acil soğutma aktif (histerezis koruması)"

        if emergency:
            self._identify_channel = None
            now_em = time.monotonic()
            need_write = (not self._was_emergency) or (
                (now_em - self._last_emergency_write_mono) >= EMERGENCY_REINFORCE_INTERVAL_SEC
            )
            if not self._was_emergency or pump_stalled:
                LOGGER.critical(
                    "ACİL DURUM (%s)! Tüm fanlar ve pompa %%100 yapılıyor.",
                    emergency_reason,
                )
                if not self._was_emergency:
                    self.event_log.add("CRITICAL", "failsafe", f"ACİL %100: {emergency_reason}")
            if need_write:
                self.client.apply_emergency_full_speed(has_kraken_direct_fan=has_kraken_fan)
                self._last_emergency_write_mono = now_em
            self._sync_rgb(
                eff_rgb,
                liquid_temp=liquid_temp,
                cpu_temp=sys_temps.cpu_temp_c,
                gpu_temp=sys_temps.gpu_temp_c,
                emergency=True,
            )
            self._was_emergency = True
            self._last_applied_fan_duty = MAX_DUTY
            self._last_channel_duties = {ch: MAX_DUTY for ch in SMART_FAN_CHANNELS}
            self._curve_flashed = False
            self._last_flashed_pump_spec = None

            notif_key = "pump_stall" if pump_stalled else "overheat"
            notif_title = (
                "KRİTİK: NZXT Pompa 0 RPM!"
                if pump_stalled
                else "ACİL: NZXT Sıvı Soğutma %100 Modunda!"
            )
            self.notifications.send_critical(
                notif_key,
                notif_title,
                f"{emergency_reason}. Tüm fanlar ve pompa %100 hızına çekildi.",
                sound_enabled=auto.sound_alerts,
            )

            return self._publish_state(
                snapshot=snapshot,
                sys_temps=sys_temps,
                effective_profile=effective_profile,
                emergency_active=True,
                emergency_reason=emergency_reason,
                pump_stall_detected=pump_stalled,
                blind_flight_active=False,
                target_pump_duty=MAX_DUTY,
                target_fan_duty=MAX_DUTY,
                game_mode_active=active_app_or_game,
                active_game_name=active_app_label,
                night_mode_active=night_active,
                turbo_remaining_sec=turbo_rem,
                health=health,
            )

        if self._was_emergency:
            LOGGER.info(
                "Acil durum sona erdi (sıvı: %s°C). Normal eğriye dönülüyor.",
                f"{liquid_temp:.1f}" if liquid_temp is not None else "N/A",
            )
            self.event_log.add("INFO", "failsafe", "Acil durum sona erdi — normal eğriye dönüldü.")
            self._was_emergency = False
            self._invalidate_hardware_cache(force_reflash_curves=True)

        # Pre-warning notification when approaching emergency (respects Smart DND)
        if liquid_temp is not None and liquid_temp >= auto.prewarn_temp_c:
            self.notifications.send_info(
                "prewarn_liquid",
                f"Sıvı Sıcaklığı Yükseliyor ({liquid_temp:.1f}°C)",
                f"Ön uyarı eşiği ({auto.prewarn_temp_c:.1f}°C) aşıldı. Acil %100 eşiği: {self.failsafe.trigger_temp_c:.0f}°C.",
                dnd_active=auto.smart_dnd and game_active,
            )

        # Turbo %100 Flush Override (non-emergency user-requested full cooling)
        if turbo_rem > 0:
            if not self._was_turbo:
                self._was_turbo = True
                self.client.apply_emergency_full_speed(has_kraken_direct_fan=has_kraken_fan)
                self._last_applied_fan_duty = MAX_DUTY
                self._last_channel_duties = {ch: MAX_DUTY for ch in SMART_FAN_CHANNELS}
                self._curve_flashed = False
                self._last_flashed_pump_spec = None
            self._sync_rgb(
                eff_rgb,
                liquid_temp=smoothed_liquid if smoothed_liquid is not None else liquid_temp,
                cpu_temp=sys_temps.cpu_temp_c,
                gpu_temp=sys_temps.gpu_temp_c,
                emergency=False,
            )
            return self._publish_state(
                snapshot=snapshot,
                sys_temps=sys_temps,
                effective_profile=effective_profile,
                emergency_active=False,
                emergency_reason="",
                pump_stall_detected=False,
                blind_flight_active=False,
                target_pump_duty=MAX_DUTY,
                target_fan_duty=MAX_DUTY,
                game_mode_active=active_app_or_game,
                active_game_name=active_app_label,
                night_mode_active=night_active,
                turbo_remaining_sec=turbo_rem,
                health=health,
            )

        if self._was_turbo:
            self._was_turbo = False
            self._invalidate_hardware_cache(force_reflash_curves=True)
            self.event_log.add("INFO", "turbo", "Turbo %100 süresi doldu — normal eğriye dönüldü.")

        if snapshot.kraken is not None and not self._curve_flashed:
            self.apply_hardware_curves(
                has_kraken_direct_fan=has_kraken_fan,
                pump_curve=eff_pump_curve,
                fan_curve=eff_fan_curve,
                force_curve_mode=active_app_or_game or night_active,
            )

        self._sync_rgb(
            eff_rgb,
            liquid_temp=smoothed_liquid if smoothed_liquid is not None else liquid_temp,
            cpu_temp=sys_temps.cpu_temp_c,
            gpu_temp=sys_temps.gpu_temp_c,
            emergency=False,
        )

        if snapshot.smart_device is not None:
            # Safe 5-second Fan Identification pulse (aborts if liquid rises >= 37°C; never stalls calibrated fans)
            if self._identify_channel is not None:
                hot_abort = liquid_temp is not None and liquid_temp >= UNSAFE_TEST_LIQUID_TEMP_C
                if time.monotonic() < self._identify_until and not hot_abort:
                    for ch in SMART_FAN_CHANNELS:
                        ch_floor = max(40, self.config.fan_channels[ch].min_duty, health.gpu_fan_floor_pct)
                        duty_id = 85 if ch == self._identify_channel else ch_floor
                        if self._last_channel_duties.get(ch) != duty_id:
                            res = self.client.set_smart_device_fan_duty(duty_id, channel=ch)
                            if res.success:
                                self._last_channel_duties[ch] = duty_id
                    self._last_applied_fan_duty = 85
                else:
                    self._identify_channel = None
                    self._identify_until = 0.0
                    self._last_channel_duties.clear()
                    self._last_applied_fan_duty = None

            if self._identify_channel is None:
                if self.config.smart_device_per_channel and not active_app_or_game:
                    applied_vals: list[int] = []
                    for ch in SMART_FAN_CHANNELS:
                        ch_cfg = self.config.fan_channels[ch]
                        ch_target = max(
                            ch_cfg.compute_duty(
                                fan_duty,
                                gpu_temp_c=sys_temps.gpu_temp_c,
                                cpu_temp_c=sys_temps.cpu_temp_c,
                                liquid_temp_c=liquid_temp,
                            ),
                            health.gpu_fan_floor_pct,
                        )
                        if should_apply_fan_duty(self._last_channel_duties.get(ch), ch_target, emergency=False):
                            res = self.client.set_smart_device_fan_duty(ch_target, channel=ch)
                            if res.success:
                                self._last_channel_duties[ch] = ch_target
                                LOGGER.info(
                                    "Sıvı: %s°C -> Smart Device V2 (%s/%s): %%%d",
                                    f"{liquid_temp:.1f}" if liquid_temp is not None else "N/A",
                                    ch,
                                    ch_cfg.temp_source,
                                    ch_target,
                                )
                            else:
                                LOGGER.warning("Smart Device V2 (%s) güncellenemedi: %s", ch, res.message)
                        applied_vals.append(self._last_channel_duties.get(ch, ch_target))
                    if applied_vals:
                        self._last_applied_fan_duty = max(applied_vals)
                else:
                    # Honor highest calibrated channel min_duty in sync mode so no fan can stall!
                    safe_sync_duty = max(fan_duty, self.config.sync_fan_min_duty())
                    if should_apply_fan_duty(self._last_applied_fan_duty, safe_sync_duty, emergency=False):
                        res = self.client.set_smart_device_fan_duty(
                            safe_sync_duty, channel=self.config.smart_device_channel
                        )
                        if res.success:
                            self._last_applied_fan_duty = safe_sync_duty
                            LOGGER.info(
                                "Sıvı: %s°C -> Smart Device V2 fan: %%%d (hedef pompa: %%%d)",
                                f"{liquid_temp:.1f}" if liquid_temp is not None else "N/A",
                                safe_sync_duty,
                                pump_duty,
                            )
                        else:
                            LOGGER.warning("Smart Device V2 güncellenemedi: %s", res.message)

        return self._publish_state(
            snapshot=snapshot,
            sys_temps=sys_temps,
            effective_profile=effective_profile,
            emergency_active=False,
            emergency_reason="",
            pump_stall_detected=False,
            blind_flight_active=False,
            target_pump_duty=pump_duty,
            target_fan_duty=self._last_applied_fan_duty if self._last_applied_fan_duty is not None else fan_duty,
            game_mode_active=active_app_or_game,
            active_game_name=active_app_label,
            night_mode_active=night_active,
            turbo_remaining_sec=0,
            health=health,
        )

    def ensure_safe_exit(self) -> None:
        """On shutdown, leave hardware running a safe non-zero curve & fan speed."""
        self.notifier.stopping("Güvenli donanım hızları uygulanarak kapatılıyor...")
        LOGGER.info("Servis durduruluyor; güvenli donanım hızları korunuyor (asla %%0 değil)...")
        self.client.set_kraken_pump_curve(self.config.pump_curve)
        safe_fan = max(
            SAFE_SHUTDOWN_FAN_DUTY,
            self.config.sync_fan_min_duty(),
            self._last_applied_fan_duty or SAFE_SHUTDOWN_FAN_DUTY,
        )
        self.client.set_smart_device_fan_duty(safe_fan, channel="sync")

    def run_forever(self) -> None:
        """Start the daemon loop with interruptible sleep and systemd watchdog."""
        self._running = True
        if self.kernel_driver_warnings:
            for warn in self.kernel_driver_warnings:
                LOGGER.warning("Çekirdek sürücü uyarısı: %s", warn)

        if self.initialize_on_start:
            init_res = self.client.initialize_all()
            if init_res.success:
                LOGGER.info("Cihazlar başlatıldı.")
            else:
                LOGGER.warning("Cihaz başlatma uyarısı: %s", init_res.message)

        self.apply_hardware_curves()
        self.notifier.ready(f"Aktif (profil={self.config.active_profile})")

        LOGGER.info(
            "Arka plan kontrol servisi çalışıyor (aralık=%.1fs, acil eşik=%.1f°C, config=%s, state=%s).",
            self.config.poll_interval_sec,
            self.failsafe.trigger_temp_c,
            self.config_path,
            self.state_path,
        )

        try:
            while self._running:
                try:
                    self.tick()
                except Exception as exc:  # pragma: no cover - defensive guard
                    LOGGER.exception("Beklenmeyen döngü hatası (servis devam ediyor): %s", exc)
                    self.notifier.watchdog("Hata sonrası kurtarma bekleniyor")

                self._wake_event.clear()
                self._wake_event.wait(timeout=self.config.poll_interval_sec)
        finally:
            self.ensure_safe_exit()


def run_diagnostics(client: LiquidctlClient) -> int:
    """Print Arch Linux liquidctl version, kernel driver, hardware, and sensor health diagnostics."""
    print("=== NZXT Control Sistem Tanılama ===")

    ver_status = check_liquidctl_version(
        binary=None if isinstance(client, MockLiquidctlClient) else client.binary
    )
    ver_tag = "[OK]" if ver_status.compatible else "[UYARI]"
    print(f"\n{ver_tag} liquidctl sürüm kontrolü: {ver_status.message}")

    drivers = inspect_kernel_drivers()
    if drivers:
        print("\n[UYARI] Çakışabilecek çekirdek sürücüleri tespit edildi:")
        for drv in drivers:
            bound_str = ", ".join(drv.bound_devices) if drv.bound_devices else "bağlı aygıt yok"
            print(f"  - {drv.module_name} (HID: {bound_str})")
            print(f"    Öneri: {drv.advisory}")
    else:
        print("\n[OK] Çakışan çekirdek sürücüsü (nzxt_smart2 / nzxt_kraken2) tespit edilmedi.")

    snap = client.get_status()
    if snap.error:
        print(f"\n[HATA] liquidctl durumu okunamadı: {snap.error}")
    else:
        print("\n[OK] liquidctl cihaz durumu:")
        if snap.kraken:
            print(
                f"  - {snap.kraken.description}: Sıvı={snap.kraken.liquid_temp_c}°C, "
                f"Pompa={snap.kraken.pump_rpm} RPM (%{snap.kraken.pump_duty_pct})"
            )
        if snap.smart_device:
            fans_str = ", ".join(
                f"{f.name}={f.rpm} RPM (%{f.duty_pct})" for f in snap.smart_device.fans
            )
            print(f"  - {snap.smart_device.description}: {fans_str}")
        for w in snap.warnings:
            print(f"  [UYARI] {w}")

    sys_temps = read_system_temps()
    print(
        f"\n[BİLGİ] Sistem sensörleri: CPU={sys_temps.cpu_temp_c}°C ({sys_temps.cpu_source or 'yok'}), "
        f"GPU={sys_temps.gpu_temp_c}°C ({sys_temps.gpu_name or sys_temps.gpu_error or 'yok'})"
    )
    return 0 if snap.ok else 1


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="NZXT Kraken X & Smart Device V2 arka plan kontrol ve failsafe servisi"
    )
    parser.add_argument("--config", type=Path, default=None, help="Yapılandırma JSON dosyası yolu")
    parser.add_argument("--state-path", type=Path, default=None, help="Canlı durum JSON dosyası yolu")
    parser.add_argument("--once", action="store_true", help="Tek bir kontrol döngüsü çalıştır ve çık")
    parser.add_argument("--check", action="store_true", help="Çekirdek sürücüsü ve donanım tanılaması yap")
    parser.add_argument("--mock", action="store_true", help="Donanım olmadan simülasyon modunda çalıştır")
    parser.add_argument("--no-init", action="store_true", help="Başlangıçta `liquidctl initialize all` çalıştırma")
    parser.add_argument("--verbose", action="store_true", help="Ayrıntılı günlük kaydı")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    cfg = load_config(args.config)
    client: LiquidctlClient = (
        MockLiquidctlClient(
            kraken_match=cfg.kraken_match,
            smart_device_match=cfg.smart_device_match,
            smart_device_channel=cfg.smart_device_channel,
        )
        if args.mock
        else LiquidctlClient(
            kraken_match=cfg.kraken_match,
            smart_device_match=cfg.smart_device_match,
            smart_device_channel=cfg.smart_device_channel,
        )
    )

    if args.check:
        return run_diagnostics(client)

    daemon = CoolingDaemon(
        config_path=args.config,
        client=client,
        initialize_on_start=not args.no_init,
        state_path=args.state_path,
    )

    if args.once:
        if not args.no_init:
            daemon.client.initialize_all()
        daemon.tick()
        return 0

    signal.signal(signal.SIGTERM, daemon.stop)
    signal.signal(signal.SIGINT, daemon.stop)
    signal.signal(signal.SIGHUP, daemon.request_reload)
    signal.signal(signal.SIGUSR1, daemon.request_resume)
    signal.signal(signal.SIGUSR2, daemon.request_turbo_toggle)
    daemon.run_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
