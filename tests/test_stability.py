"""Unit tests for the 5 critical stability upgrades:
1. Suspend/resume detection & re-init recovery
2. Single-writer `/run/nzxt-control/state.json` IPC
3. Pump stall (0 RPM), blind-flight (3 errors), and CPU >= 85°C secondary failsafe
4. systemd sd_notify / WATCHDOG=1 heartbeats
5. Arch Linux kernel driver conflict detection (nzxt_smart2 / nzxt_kraken2)
"""

import os
import socket
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from nzxt_control.config import ControlConfig, save_config
from nzxt_control.daemon import CoolingDaemon
from nzxt_control.diagnostics import get_kernel_driver_warnings, inspect_kernel_drivers
from nzxt_control.liquidctl_client import (
    FanChannelReading,
    HardwareSnapshot,
    MockLiquidctlClient,
    SmartDeviceStatus,
)
from nzxt_control.safety import BLIND_FLIGHT_FAN_DUTY, MAX_DUTY
from nzxt_control.sdnotify import SystemdNotifier
from nzxt_control.sensors import SystemTemps
from nzxt_control.state import read_fresh_daemon_state


class TestStabilityUpgrades(unittest.TestCase):
    def test_sd_notify_sends_ready_and_watchdog_over_unix_socket(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sock_path = os.path.join(tmp, "notify.sock")
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as server:
                server.bind(sock_path)
                server.settimeout(1.0)

                notifier = SystemdNotifier(socket_path=sock_path)
                self.assertTrue(notifier.enabled)
                self.assertTrue(notifier.ready("Başladı"))
                self.assertEqual(server.recv(1024).decode("utf-8"), "READY=1\nSTATUS=Başladı")

                self.assertTrue(notifier.watchdog("Sıvı: 31.2°C"))
                self.assertEqual(
                    server.recv(1024).decode("utf-8"), "WATCHDOG=1\nSTATUS=Sıvı: 31.2°C"
                )

    def test_single_writer_state_file_roundtrip_and_freshness(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            state_path = Path(tmp) / "state.json"
            save_config(ControlConfig(), cfg_path)

            client = MockLiquidctlClient()
            client.set_simulated_liquid_temp(33.2)
            daemon = CoolingDaemon(
                config_path=cfg_path,
                state_path=state_path,
                client=client,
                initialize_on_start=False,
                sys_temps_reader=lambda: SystemTemps(cpu_temp_c=52.0, cpu_source="hwmon:k10temp"),
                kernel_warnings_reader=lambda: [],
            )

            daemon.tick()
            loaded = read_fresh_daemon_state(state_path)
            self.assertIsNotNone(loaded)
            assert loaded is not None
            self.assertEqual(loaded.daemon_pid, os.getpid())
            self.assertEqual(loaded.snapshot.kraken.liquid_temp_c, 33.2)  # type: ignore[union-attr]
            self.assertEqual(loaded.system_temps.cpu_temp_c, 52.0)
            self.assertFalse(loaded.emergency_active)

            # Stale state (> max_age) must return None so GUI falls back gracefully
            stale = read_fresh_daemon_state(state_path, max_age_sec=-1.0)
            self.assertIsNone(stale)

    def test_pump_stall_zero_rpm_triggers_immediate_100_and_notification(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            state_path = Path(tmp) / "state.json"
            save_config(ControlConfig(), cfg_path)

            client = MockLiquidctlClient()
            client.set_simulated_liquid_temp(30.0)
            client.set_simulated_pump_rpm(0)

            notif = MagicMock()
            daemon = CoolingDaemon(
                config_path=cfg_path,
                state_path=state_path,
                client=client,
                initialize_on_start=False,
                notifications=notif,
                sys_temps_reader=lambda: SystemTemps(cpu_temp_c=60.0),
                kernel_warnings_reader=lambda: [],
            )

            state = daemon.tick()
            self.assertTrue(state.emergency_active)
            self.assertTrue(state.pump_stall_detected)
            self.assertEqual(client._fan_duty, MAX_DUTY)
            self.assertEqual(client._fixed_pump_duty, MAX_DUTY)
            notif.send_critical.assert_called_once()

    def test_blind_flight_after_3_errors_reinitializes_and_ramps_fans(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            state_path = Path(tmp) / "state.json"
            save_config(ControlConfig(), cfg_path)

            client = MockLiquidctlClient()
            client.set_simulated_error("USB HID read timeout")

            notif = MagicMock()
            daemon = CoolingDaemon(
                config_path=cfg_path,
                state_path=state_path,
                client=client,
                initialize_on_start=False,
                notifications=notif,
                sys_temps_reader=lambda: SystemTemps(cpu_temp_c=55.0),
                kernel_warnings_reader=lambda: [],
            )

            # Errors 1 and 2: not blind-flight yet
            s1 = daemon.tick()
            s2 = daemon.tick()
            self.assertFalse(s1.blind_flight_active)
            self.assertFalse(s2.blind_flight_active)
            self.assertEqual(client.init_call_count, 0)

            # Error 3: triggers re-init + blind-flight 90% fan + critical notification
            s3 = daemon.tick()
            self.assertTrue(s3.blind_flight_active)
            self.assertTrue(s3.emergency_active)
            self.assertEqual(client.init_call_count, 1)
            self.assertGreaterEqual(client._fan_duty, BLIND_FLIGHT_FAN_DUTY)
            notif.send_critical.assert_called_once()

    def test_cpu_secondary_failsafe_when_kraken_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            state_path = Path(tmp) / "state.json"
            save_config(ControlConfig(), cfg_path)

            client = MockLiquidctlClient()
            # Simulate Kraken missing while Smart Device V2 is still online
            client.get_status = lambda: HardwareSnapshot(  # type: ignore[method-assign]
                kraken=None,
                smart_device=SmartDeviceStatus(
                    description="NZXT Smart Device V2",
                    fans=[FanChannelReading(name="Fan 1", rpm=1000, duty_pct=45)],
                ),
                warnings=["Kraken bulunamadı"],
            )

            notif = MagicMock()
            daemon = CoolingDaemon(
                config_path=cfg_path,
                state_path=state_path,
                client=client,
                initialize_on_start=False,
                notifications=notif,
                sys_temps_reader=lambda: SystemTemps(cpu_temp_c=88.0, cpu_source="hwmon:k10temp"),
                kernel_warnings_reader=lambda: [],
            )

            state = daemon.tick()
            self.assertTrue(state.emergency_active)
            self.assertEqual(client._fan_duty, MAX_DUTY)

    def test_suspend_resume_detection_triggers_reinit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            state_path = Path(tmp) / "state.json"
            save_config(ControlConfig(), cfg_path)

            client = MockLiquidctlClient()
            client.set_simulated_liquid_temp(31.0)
            daemon = CoolingDaemon(
                config_path=cfg_path,
                state_path=state_path,
                client=client,
                initialize_on_start=False,
                sys_temps_reader=lambda: SystemTemps(cpu_temp_c=45.0),
                kernel_warnings_reader=lambda: [],
            )

            # Explicit SIGUSR1 resume request from systemd-sleep hook
            daemon.request_resume()
            daemon.tick()
            self.assertEqual(client.init_call_count, 1)

            # Wall-clock sleep jump (+120 seconds)
            now_wall = time.time()
            self.assertTrue(daemon.detect_suspend_resume(now_wall=now_wall + 120.0))

    def test_kernel_driver_conflict_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mod_root = Path(tmp) / "module"
            hid_root = Path(tmp) / "hid_drivers"
            (mod_root / "nzxt_smart2").mkdir(parents=True)
            smart_hid = hid_root / "nzxt-smart2"
            smart_hid.mkdir(parents=True)
            dummy_dev = Path(tmp) / "dev_target"
            dummy_dev.mkdir()
            (smart_hid / "0003:1E71:2006.0004").symlink_to(dummy_dev)

            found = inspect_kernel_drivers(mod_root, hid_root)
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0].module_name, "nzxt_smart2")
            self.assertEqual(found[0].bound_devices, ["0003:1E71:2006.0004"])

            warnings = get_kernel_driver_warnings(mod_root, hid_root)
            self.assertEqual(len(warnings), 1)
            self.assertIn("nzxt_smart2", warnings[0])

    def test_fan_hunting_jitter_does_not_spam_usb_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            state_path = Path(tmp) / "state.json"
            save_config(ControlConfig(), cfg_path)

            client = MockLiquidctlClient()
            write_count = 0
            orig_set_fan = client.set_smart_device_fan_duty

            def counting_set_fan(duty_pct, channel=None):
                nonlocal write_count
                write_count += 1
                return orig_set_fan(duty_pct, channel)

            client.set_smart_device_fan_duty = counting_set_fan  # type: ignore[method-assign]
            daemon = CoolingDaemon(
                config_path=cfg_path,
                state_path=state_path,
                client=client,
                initialize_on_start=False,
                sys_temps_reader=lambda: SystemTemps(cpu_temp_c=45.0),
                kernel_warnings_reader=lambda: [],
            )

            # Oscillate 31.9°C <-> 32.0°C for 10 ticks: should write ONLY ONCE!
            for temp in (31.9, 32.0, 31.9, 32.0, 31.9, 32.0, 31.9, 32.0, 31.9, 32.0):
                client.set_simulated_liquid_temp(temp)
                daemon.tick()

            self.assertEqual(write_count, 1)


if __name__ == "__main__":
    unittest.main()
