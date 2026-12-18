"""Comprehensive unit tests covering all 30 stability, health, automation, and CLI features."""

import datetime
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from nzxt_control.automation import GameDetector, TurboTimer, is_in_night_window
from nzxt_control.autostart import is_autostart_enabled, set_autostart_enabled
from nzxt_control.cli import build_status_line, build_waybar_payload, generate_support_bundle
from nzxt_control.config import (
    AppSyncRule,
    ControlConfig,
    FanChannelConfig,
    export_config_file,
    import_config_file,
    load_config,
    save_config,
)
from nzxt_control.daemon import CoolingDaemon
from nzxt_control.diagnostics import evaluate_liquidctl_version
from nzxt_control.health import HealthMonitor, TelemetryCsvRecorder
from nzxt_control.liquidctl_client import (
    FanChannelReading,
    HardwareSnapshot,
    KrakenStatus,
    MockLiquidctlClient,
    SmartDeviceStatus,
)
from nzxt_control.safety import MAX_DUTY
from nzxt_control.sensors import SystemTemps
from nzxt_control.state import consume_daemon_command, send_daemon_command


class TestAdvancedFeatures(unittest.TestCase):
    def test_config_backup_auto_recovers_after_corruption(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg = ControlConfig()
            cfg.apply_profile("performance")
            save_config(cfg, cfg_path)

            # Second save creates `.bak` of the valid config
            cfg.apply_profile("silent")
            save_config(cfg, cfg_path)
            self.assertTrue(cfg_path.with_suffix(".json.bak").exists())

            # Simulate sudden power-loss corruption of main config.json
            cfg_path.write_text("{CORRUPT_POWER_LOSS", encoding="utf-8")
            recovered = load_config(cfg_path)
            # Recovered from `.bak` (performance), not wiped to default balanced!
            self.assertEqual(recovered.active_profile, "performance")

    def test_custom_named_profiles_and_export_import(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            export_path = Path(tmp) / "shared-profile.json"
            cfg = ControlConfig()
            cfg.apply_profile("performance")
            cfg.save_named_profile("Yaz Oyun")
            cfg.apply_profile("silent")
            cfg.load_named_profile("Yaz Oyun")
            self.assertEqual(dict(cfg.fan_curve)[30], 65)

            export_config_file(cfg, export_path)
            imported = import_config_file(export_path)
            self.assertIn("Yaz Oyun", imported.custom_profiles)

    def test_game_detector_activation_and_exit_cooldown(self) -> None:
        gd = GameDetector(exit_cooldown_sec=30.0)
        active, name = gd.evaluate(True, ["cs2", "gamescope"], ["bash", "cs2"], now=100.0)
        self.assertTrue(active)
        self.assertEqual(name, "cs2")

        # 10s after exit: still inside cooldown -> no profile flapping
        active, _ = gd.evaluate(True, ["cs2"], ["bash"], now=110.0)
        self.assertTrue(active)

        # 35s after exit: cleanly deactivated
        active, name = gd.evaluate(True, ["cs2"], ["bash"], now=135.0)
        self.assertFalse(active)
        self.assertEqual(name, "")

    def test_night_schedule_wraps_across_midnight(self) -> None:
        self.assertTrue(is_in_night_window(23, 8, datetime.datetime(2026, 12, 18, 23, 30)))
        self.assertTrue(is_in_night_window(23, 8, datetime.datetime(2026, 12, 19, 3, 15)))
        self.assertFalse(is_in_night_window(23, 8, datetime.datetime(2026, 12, 19, 14, 0)))

    def test_turbo_timer_countdown_and_cancel(self) -> None:
        tt = TurboTimer()
        tt.activate(300.0, now=1000.0)
        self.assertTrue(tt.is_active(now=1100.0))
        self.assertEqual(tt.remaining_sec(now=1100.0), 200)
        self.assertFalse(tt.is_active(now=1305.0))
        tt.activate(300.0, now=2000.0)
        tt.cancel()
        self.assertFalse(tt.is_active(now=2010.0))

    def test_health_monitor_dt_dt_fan_stall_pump_wear_delta_stuck_and_gpu_floor(self) -> None:
        hm = HealthMonitor(gpu_boost_temp_c=83.0, prewarn_liquid_temp_c=37.5)

        def make_snap(liq: float, rpm: int, p_duty: int, f1_rpm: int) -> HardwareSnapshot:
            return HardwareSnapshot(
                kraken=KrakenStatus(liquid_temp_c=liq, pump_rpm=rpm, pump_duty_pct=p_duty),
                smart_device=SmartDeviceStatus(
                    fans=[FanChannelReading(name="Fan 1", rpm=f1_rpm, duty_pct=50)]
                ),
            )

        # Baseline normal spin so Fan 1 is known active
        a0 = hm.evaluate(make_snap(32.0, 2200, 65, 1100), SystemTemps(cpu_temp_c=55.0, gpu_temp_c=60.0), now=100.0)
        self.assertEqual(a0.score, 100)

        # Fast liquid spike (+2.0°C in 30s = +4.0°C/min) + Fan 1 stalls + GPU hits 85°C + pump degraded
        hm.evaluate(make_snap(33.0, 800, 70, 0), SystemTemps(cpu_temp_c=88.0, gpu_temp_c=85.0), now=115.0)
        hm.evaluate(make_snap(33.5, 800, 70, 0), SystemTemps(cpu_temp_c=88.0, gpu_temp_c=85.0), now=125.0)
        a3 = hm.evaluate(make_snap(34.5, 800, 70, 0), SystemTemps(cpu_temp_c=88.0, gpu_temp_c=85.0), now=135.0)

        self.assertGreaterEqual(a3.liquid_rate_c_per_min, 2.0)
        self.assertIn("Fan 1", a3.fan_stall_channels)
        self.assertTrue(a3.pump_degraded)
        self.assertGreaterEqual(a3.gpu_fan_floor_pct, 75)
        self.assertGreaterEqual(a3.recommended_fan_boost_pct, 25)
        self.assertLess(a3.score, 60)

        # Stuck sensor detection: brief idle spike must NOT false-trigger; sustained >=75°C load over >=300s MUST trigger
        hm2 = HealthMonitor()
        hm2.evaluate(make_snap(31.0, 2000, 60, 1000), SystemTemps(cpu_temp_c=40.0), now=1000.0)
        # Brief 1-sample spike to 68°C after 200s -> must NOT trigger false USB reset!
        not_stuck = hm2.evaluate(make_snap(31.0, 2000, 60, 1000), SystemTemps(cpu_temp_c=68.0), now=1200.0)
        self.assertFalse(not_stuck.stuck_sensor)
        # Sustained 80°C load across 300s with completely frozen liquid temp -> MUST trigger!
        hm2.evaluate(make_snap(31.0, 2000, 60, 1000), SystemTemps(cpu_temp_c=80.0), now=1250.0)
        hm2.evaluate(make_snap(31.0, 2000, 60, 1000), SystemTemps(cpu_temp_c=80.0), now=1300.0)
        stuck = hm2.evaluate(make_snap(31.0, 2000, 60, 1000), SystemTemps(cpu_temp_c=80.0), now=1350.0)
        self.assertTrue(stuck.stuck_sensor)

    def test_daemon_gamemode_turbo_command_and_waybar_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            state_path = Path(tmp) / "state.json"
            cmd_path = Path(tmp) / "command.json"

            cfg = ControlConfig()
            cfg.apply_profile("silent")
            cfg.automation.game_mode_enabled = True
            cfg.automation.game_profile = "performance"
            save_config(cfg, cfg_path)

            client = MockLiquidctlClient()
            client.set_simulated_liquid_temp(30.0)

            daemon = CoolingDaemon(
                config_path=cfg_path,
                state_path=state_path,
                command_path=cmd_path,
                client=client,
                initialize_on_start=False,
                notifications=MagicMock(),
                sys_temps_reader=lambda: SystemTemps(cpu_temp_c=64.0, gpu_temp_c=70.0),
                kernel_warnings_reader=lambda: [],
                process_list_reader=lambda: ["bash", "gamescope", "cs2"],
            )

            # GameMode should auto-switch from silent (35% at 30°C) to performance (65% at 30°C)!
            st = daemon.tick()
            self.assertTrue(st.game_mode_active)
            self.assertEqual(st.active_profile, "performance")
            self.assertEqual(client._fan_duty, 65)

            # Trigger Turbo %100 via command.json (unprivileged wheel IPC)
            self.assertTrue(send_daemon_command("turbo", {"duration_sec": 300}, command_path=cmd_path))
            st_turbo = daemon.tick()
            self.assertGreater(st_turbo.turbo_remaining_sec, 0)
            self.assertEqual(client._fan_duty, MAX_DUTY)

            # Waybar JSON payload must cleanly report turbo class and tooltip
            wb = build_waybar_payload(st_turbo)
            self.assertEqual(wb["class"], "turbo")
            self.assertIn("30.0°C", str(wb["text"]))
            self.assertIn("Oyun Modu", str(wb["tooltip"]))

            # Support bundle Markdown generation
            report = generate_support_bundle(cfg_path, state_path, mock=True)
            self.assertIn("NZXT Control Tanılama Raporu", report)

    def test_csv_recorder_and_xdg_autostart(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rec = TelemetryCsvRecorder()
            csv_path = rec.start(Path(tmp))
            rec.record(
                MockLiquidctlClient().get_status(),
                SystemTemps(cpu_temp_c=50.0, gpu_temp_c=45.0),
                profile="balanced",
                emergency=False,
            )
            rec.stop()
            lines = csv_path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 2)
            self.assertIn("liquid_temp_c", lines[0])

            auto_file = Path(tmp) / "nzxt-control.desktop"
            self.assertFalse(is_autostart_enabled(auto_file))
            set_autostart_enabled(True, auto_file)
            self.assertTrue(is_autostart_enabled(auto_file))
            set_autostart_enabled(False, auto_file)
            self.assertFalse(is_autostart_enabled(auto_file))

            cmd_file = Path(tmp) / "cmd.json"
            send_daemon_command("reinit_usb", {}, command_path=cmd_file)
            consumed = consume_daemon_command(cmd_file)
            self.assertEqual(consumed["action"], "reinit_usb")  # type: ignore[index]
            self.assertIsNone(consume_daemon_command(cmd_file))

    def test_per_channel_gpu_source_and_identify_fan_command(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            state_path = Path(tmp) / "state.json"
            cmd_path = Path(tmp) / "command.json"

            cfg = ControlConfig()
            cfg.apply_profile("balanced")
            cfg.smart_device_per_channel = True
            cfg.fan_channels["fan3"].temp_source = "gpu"
            cfg.fan_channels["fan3"].offset_pct = 0
            save_config(cfg, cfg_path)

            client = MockLiquidctlClient()
            client.set_simulated_liquid_temp(28.0)  # Liquid cool, GPU hot (70°C -> 75% duty)

            daemon = CoolingDaemon(
                config_path=cfg_path,
                state_path=state_path,
                command_path=cmd_path,
                client=client,
                initialize_on_start=False,
                notifications=MagicMock(),
                sys_temps_reader=lambda: SystemTemps(cpu_temp_c=45.0, gpu_temp_c=70.0),
                kernel_warnings_reader=lambda: [],
                process_list_reader=lambda: [],
            )

            daemon.tick()
            # Fan 3 follows GPU (70°C -> 75%), while Fan 1 follows liquid (~41%)
            self.assertEqual(client._channel_duties["fan3"], 75)
            self.assertLess(client._channel_duties["fan1"], 55)

            # Identify Fan 2 (5s @ 85%, others safe 40%)
            send_daemon_command("identify_fan", {"channel": "fan2", "duration_sec": 5}, command_path=cmd_path)
            daemon.tick()
            self.assertEqual(client._channel_duties["fan2"], 85)
            self.assertEqual(client._channel_duties["fan1"], 40)
            self.assertEqual(client._channel_duties["fan3"], 40)

    def test_app_sync_per_application_cooling_and_rgb_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            state_path = Path(tmp) / "state.json"

            cfg = ControlConfig()
            cfg.apply_profile("silent")
            cfg.automation.app_sync_rules = [
                AppSyncRule(process_name="blender", cooling_profile="performance", rgb_preset="crimson")
            ]
            save_config(cfg, cfg_path)

            client = MockLiquidctlClient()
            client.set_simulated_liquid_temp(30.0)

            daemon = CoolingDaemon(
                config_path=cfg_path,
                state_path=state_path,
                client=client,
                initialize_on_start=False,
                notifications=MagicMock(),
                sys_temps_reader=lambda: SystemTemps(cpu_temp_c=72.0, gpu_temp_c=65.0),
                kernel_warnings_reader=lambda: [],
                process_list_reader=lambda: ["bash", "blender"],
            )

            st = daemon.tick()
            self.assertTrue(st.game_mode_active)
            self.assertEqual(st.active_game_name, "blender")
            self.assertEqual(st.active_profile, "performance")
            # Performance at 30°C = 65% fan, and crimson RGB preset applied (tai-chi on Kraken ring)
            self.assertEqual(client._fan_duty, 65)
            self.assertIn("tai-chi", client._applied_rgb["kraken:ring"])

    def test_liquidctl_version_check_calibration_and_kde_status_line(self) -> None:
        # liquidctl version compatibility checks
        v_ok = evaluate_liquidctl_version("liquidctl v1.13.0 (Linux-6.12)")
        self.assertTrue(v_ok.compatible)
        self.assertEqual(v_ok.parsed_version, (1, 13, 0))

        v_old = evaluate_liquidctl_version("liquidctl v1.10.0")
        self.assertFalse(v_old.compatible)

        v_major = evaluate_liquidctl_version("liquidctl v2.0.0")
        self.assertFalse(v_major.compatible)

        # Safe PWM Min-Start calibration: simulate fan1 stalling at 30% but spinning at >= 35%
        client = MockLiquidctlClient()
        orig_status = client.get_status

        def flaky_low_pwm_status():
            snap = orig_status()
            if snap.smart_device and client._channel_duties["fan1"] < 35:
                snap.smart_device.fans[0].rpm = 0
            return snap

        client.get_status = flaky_low_pwm_status  # type: ignore[method-assign]
        beats: list[str] = []
        cal = client.calibrate_fan_min_start("fan1", settle_sec=0.0, heartbeat_cb=beats.append)
        self.assertTrue(cal.success)
        # Lowest stable spin was 35% + 5% dust/aging safety margin = 40%
        self.assertEqual(cal.recommended_min_duty, 40)
        self.assertGreaterEqual(len(beats), 3)
        self.assertGreaterEqual(client._channel_duties["fan1"], 55)  # Restored safely after test

        # FanChannelConfig honors calibrated min_duty floor
        fcfg = FanChannelConfig(label="DC Fan", mode="curve", offset_pct=-10, min_duty=35).sanitized()
        self.assertEqual(fcfg.compute_duty(35), 35)

        # KDE Plasma single-line status helper
        self.assertEqual(build_status_line(None), "NZXT: Servis Pasif")

    def test_daemon_single_writer_calibrate_fan_command_persists_min_duty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            state_path = Path(tmp) / "state.json"
            cmd_path = Path(tmp) / "command.json"
            save_config(ControlConfig(), cfg_path)

            client = MockLiquidctlClient()
            orig_status = client.get_status

            def flaky_fan2():
                snap = orig_status()
                if snap.smart_device and client._channel_duties["fan2"] < 40:
                    snap.smart_device.fans[1].rpm = 0
                return snap

            client.get_status = flaky_fan2  # type: ignore[method-assign]
            daemon = CoolingDaemon(
                config_path=cfg_path,
                state_path=state_path,
                command_path=cmd_path,
                client=client,
                initialize_on_start=False,
                notifications=MagicMock(),
                sys_temps_reader=lambda: SystemTemps(cpu_temp_c=45.0),
                kernel_warnings_reader=lambda: [],
                process_list_reader=lambda: [],
            )

            send_daemon_command("calibrate_fan", {"channel": "fan2", "settle_sec": 0.0}, command_path=cmd_path)
            st = daemon.tick()
            # Lowest stable spin was 40% + 5% dust/aging safety margin = 45%
            self.assertEqual(daemon.config.fan_channels["fan2"].min_duty, 45)
            reloaded = load_config(cfg_path)
            self.assertEqual(reloaded.fan_channels["fan2"].min_duty, 45)
            self.assertTrue(any("FAN2 kalibre edildi" in str(e.get("message", "")) for e in st.recent_events))

    def test_hardware_longevity_and_anti_stress_safeguards(self) -> None:
        from nzxt_control.rgb import RgbChannelConfig, RgbLightingConfig

        # 1. Kraken Logo rejects unsupported multi-LED ring effects & caps super-fixed to 1 LED
        logo_bad = RgbChannelConfig(mode="marquee-4", colors=["ff0000"]).sanitized(
            allow_kraken_only=True, is_kraken_logo=True
        )
        self.assertEqual(logo_bad.mode, "breathing")
        logo_sf = RgbChannelConfig(mode="super-fixed", colors=["ff0000"] * 8).sanitized(
            allow_kraken_only=True, is_kraken_logo=True
        )
        self.assertEqual(len(logo_sf.colors), 1)

        # 2. Config hard limits: emergency_temp <= 40.0°C, prewarn <= emergency - 1.5°C, poll >= 1.5s
        unsafe_cfg = ControlConfig(emergency_temp_c=45.0, poll_interval_sec=0.2)
        unsafe_cfg.automation.prewarn_temp_c = 39.5
        unsafe_cfg.emergency_temp_c = 37.0
        clean_cfg = unsafe_cfg.sanitized()
        self.assertLessEqual(clean_cfg.emergency_temp_c, 40.0)
        self.assertLessEqual(clean_cfg.automation.prewarn_temp_c, clean_cfg.emergency_temp_c - 1.5)
        self.assertGreaterEqual(clean_cfg.poll_interval_sec, 1.5)

        # 3. TurboTimer caps excessive durations at 1800s (30 min)
        tt = TurboTimer()
        tt.activate(999999.0, now=100.0)
        self.assertLessEqual(tt.remaining_sec(now=100.0), 1800)

        # 4. Fixed/offset fan channel never starves radiator at >= 38°C liquid temp
        fixed_low = FanChannelConfig(label="Rad", mode="fixed", fixed_duty=35).sanitized()
        self.assertGreaterEqual(fixed_low.compute_duty(85, liquid_temp_c=38.2), 85)

        # 5. Calibration refuses to start when liquid temp >= 37°C
        hot_client = MockLiquidctlClient()
        hot_client.set_simulated_liquid_temp(38.0)
        refused = hot_client.calibrate_fan_min_start("fan1", settle_sec=0.0)
        self.assertFalse(refused.success)

        # 6. Daemon safeguards: sync min_duty floor, no emergency USB flood, no redundant curve flash, no RGB spam
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            state_path = Path(tmp) / "state.json"
            cmd_path = Path(tmp) / "command.json"

            cfg = ControlConfig()
            cfg.apply_profile("silent")  # 25°C -> 30% fan
            cfg.smart_device_per_channel = False
            cfg.fan_channels["fan2"].min_duty = 45
            cfg.rgb = RgbLightingConfig(
                enabled=True,
                kraken_sync=True,
                kraken_ring=RgbChannelConfig(mode="cpu-temp", colors=["00d4ff"]),
                smart_sync=True,
                smart_led1=RgbChannelConfig(mode="cpu-temp", colors=["00d4ff"]),
            )
            save_config(cfg, cfg_path)

            client = MockLiquidctlClient()
            client.set_simulated_liquid_temp(25.0)
            pump_writes = 0
            emerg_writes = 0
            rgb_writes = 0

            orig_pump = client.set_kraken_pump_curve
            orig_emerg = client.apply_emergency_full_speed
            orig_k_rgb = client.set_kraken_color

            def count_pump(c):
                nonlocal pump_writes
                pump_writes += 1
                return orig_pump(c)

            def count_emerg(**kw):
                nonlocal emerg_writes
                emerg_writes += 1
                return orig_emerg(**kw)

            def count_rgb(*a, **kw):
                nonlocal rgb_writes
                rgb_writes += 1
                return orig_k_rgb(*a, **kw)

            client.set_kraken_pump_curve = count_pump  # type: ignore[method-assign]
            client.apply_emergency_full_speed = count_emerg  # type: ignore[method-assign]
            client.set_kraken_color = count_rgb  # type: ignore[method-assign]

            cpu_vals = [45.0]
            daemon = CoolingDaemon(
                config_path=cfg_path,
                state_path=state_path,
                command_path=cmd_path,
                client=client,
                initialize_on_start=False,
                notifications=MagicMock(),
                sys_temps_reader=lambda: SystemTemps(cpu_temp_c=cpu_vals[0]),
                kernel_warnings_reader=lambda: [],
                process_list_reader=lambda: [],
            )

            # Sync mode MUST respect fan2's calibrated 45% min_duty even in silent profile (30%)!
            daemon.tick()
            self.assertEqual(client._fan_duty, 45)
            self.assertEqual(pump_writes, 1)

            # Rapid CPU temp fluctuations inside 6s window must NOT spam RGB USB writes!
            initial_rgb = rgb_writes
            cpu_vals[0] = 65.0
            daemon.tick()
            cpu_vals[0] = 80.0
            daemon.tick()
            self.assertEqual(rgb_writes, initial_rgb)

            # identify_fan must NOT drop fan2 below its calibrated 45% min_duty
            send_daemon_command("identify_fan", {"channel": "fan1", "duration_sec": 5}, command_path=cmd_path)
            daemon.tick()
            self.assertEqual(client._channel_duties["fan1"], 85)
            self.assertEqual(client._channel_duties["fan2"], 45)

            # Emergency full speed writes ONCE on entry, not every 2s tick!
            client.set_simulated_liquid_temp(41.5)
            daemon.tick()
            daemon.tick()
            daemon.tick()
            self.assertEqual(emerg_writes, 1)


if __name__ == "__main__":
    unittest.main()
