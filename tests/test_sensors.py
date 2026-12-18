"""Unit tests for CPU (hwmon) and GPU (nvidia-smi) temperature readers."""

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from nzxt_control.sensors import read_cpu_temp_hwmon, read_gpu_temperature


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
        with patch("shutil.which", return_value=None):
            temp, name, err = read_gpu_temperature()

        self.assertIsNone(temp)
        self.assertEqual(name, "")
        self.assertIsNotNone(err)


if __name__ == "__main__":
    unittest.main()
