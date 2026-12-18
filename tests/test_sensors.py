"""Unit tests for CPU (hwmon) and GPU (nvidia-smi) temperature readers."""

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from nzxt_control.sensors import (
    read_cpu_temp_hwmon,
    read_gpu_temp_hwmon,
    read_gpu_temperature,
    read_system_specs,
    read_system_temps,
)


class TestSensors(unittest.TestCase):
    def test_read_cpu_temp_hwmon_prefers_package_or_tctl(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hw0 = root / "hwmon0"
            hw0.mkdir()
            (hw0 / "name").write_text("k10temp\n", encoding="utf-8")
            (hw0 / "temp1_label").write_text("Tctl\n", encoding="utf-8")
            (hw0 / "temp1_input").write_text("54250\n", encoding="utf-8")
            (hw0 / "temp2_label").write_text("Tccd1\n", encoding="utf-8")
            (hw0 / "temp2_input").write_text("49000\n", encoding="utf-8")

            temp, source = read_cpu_temp_hwmon(hwmon_root=root)
            self.assertEqual(temp, 54.2)
            self.assertEqual(source, "hwmon:k10temp")

    def test_read_gpu_temperature_parses_nvidia_smi(self) -> None:
        completed = subprocess.CompletedProcess(
            args=["nvidia-smi"],
            returncode=0,
            stdout="NVIDIA GeForce RTX 4080, 47\n",
            stderr="",
        )
        with patch("shutil.which", return_value="/usr/bin/nvidia-smi"), patch(
            "subprocess.run", return_value=completed
        ):
            temp, name, err = read_gpu_temperature()

        self.assertEqual(temp, 47.0)
        self.assertEqual(name, "NVIDIA GeForce RTX 4080")
        self.assertIsNone(err)

    def test_read_gpu_temperature_handles_missing_binary(self) -> None:
        with tempfile.TemporaryDirectory() as empty_hwmon, patch("shutil.which", return_value=None):
            temp, name, err = read_gpu_temperature(hwmon_root=Path(empty_hwmon))

        self.assertIsNone(temp)
        self.assertEqual(name, "")
        self.assertIsNotNone(err)

    def test_read_gpu_temperature_falls_back_to_amdgpu_hwmon(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hw = root / "hwmon1"
            hw.mkdir()
            (hw / "name").write_text("amdgpu\n", encoding="utf-8")
            (hw / "temp1_label").write_text("edge\n", encoding="utf-8")
            (hw / "temp1_input").write_text("61500\n", encoding="utf-8")

            t_hw, src_hw = read_gpu_temp_hwmon(hwmon_root=root)
            self.assertEqual(t_hw, 61.5)
            self.assertIn("amdgpu", src_hw)

            with patch("shutil.which", return_value=None):
                temp, name, err = read_gpu_temperature(hwmon_root=root)
            self.assertEqual(temp, 61.5)
            self.assertIn("amdgpu", name)
            self.assertIsNone(err)

    def test_extended_pc_monitoring_and_specs(self) -> None:
        completed = subprocess.CompletedProcess(
            args=["nvidia-smi"],
            returncode=0,
            stdout="NVIDIA GeForce RTX 4080, 52, 64, 2520, 215.4, 6144, 16384\n",
            stderr="",
        )
        with patch("shutil.which", return_value="/usr/bin/nvidia-smi"), patch(
            "subprocess.run", return_value=completed
        ):
            st = read_system_temps()

        self.assertEqual(st.gpu_temp_c, 52.0)
        self.assertEqual(st.gpu_usage_pct, 64.0)
        self.assertEqual(st.gpu_freq_mhz, 2520)
        self.assertEqual(st.gpu_power_w, 215.4)
        self.assertEqual(st.gpu_vram_used_mb, 6144)
        self.assertEqual(st.gpu_vram_total_mb, 16384)
        self.assertIsNotNone(st.ram_total_gb)
        self.assertIsNotNone(st.disk_total_gb)

        specs = read_system_specs(gpu_name_hint=st.gpu_name)
        self.assertEqual(specs.gpu_name, "NVIDIA GeForce RTX 4080")
        self.assertGreater(specs.cpu_cores, 0)


if __name__ == "__main__":
    unittest.main()
