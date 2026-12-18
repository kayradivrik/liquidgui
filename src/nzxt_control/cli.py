"""CLI power-user commands: Waybar JSON status, profile/RGB switches, Turbo, and support bundle."""

from __future__ import annotations

import argparse
import copy
import json
import platform
import time
from pathlib import Path
from typing import Optional

from . import __version__
from .config import (
    BUILTIN_PROFILES,
    PROFILE_LABELS,
    SMART_FAN_CHANNELS,
    load_config,
    resolve_config_path,
    save_config,
)
from .diagnostics import check_liquidctl_version, inspect_kernel_drivers
from .liquidctl_client import LiquidctlClient, MockLiquidctlClient
from .rgb import RGB_PRESETS
from .sensors import read_system_temps
from .state import (
    DaemonState,
    read_fresh_daemon_state,
    resolve_command_path,
    send_daemon_command,
    signal_daemon_reload,
)


def build_waybar_payload(state: Optional[DaemonState]) -> dict[str, object]:
    """Build a Waybar/Polybar custom-module JSON payload with zero USB overhead."""
    if state is None:
        return {
            "text": "Sıvı N/A",
            "tooltip": "NZXT Control servisi çalışmıyor (systemctl start nzxt-control.service)",
            "class": "disconnected",
            "percentage": 0,
        }

    k = state.snapshot.kraken
    liq = k.liquid_temp_c if k else None
    rpm = k.pump_rpm if k else None
    cpu = state.system_temps.cpu_temp_c
    gpu = state.system_temps.gpu_temp_c

    if state.pump_stall_detected:
        css_class = "critical"
        text = "POMPA 0 RPM"
    elif state.emergency_active:
        css_class = "critical"
        text = f"ACİL {liq:.1f}°C" if liq is not None else "ACİL"
    elif state.turbo_remaining_sec > 0:
        css_class = "turbo"
        text = f"TURBO {liq:.1f}°C" if liq is not None else "TURBO"
    elif liq is not None and liq >= 36.0:
        css_class = "warning"
        text = f"Sıvı {liq:.1f}°C"
    elif liq is not None:
        css_class = "normal"
        text = f"Sıvı {liq:.1f}°C"
    else:
        css_class = "disconnected"
        text = "Sıvı --°C"

    prof_label = PROFILE_LABELS.get(state.active_profile, state.active_profile)
    lines = [
        f"Sıvı: {liq:.1f}°C" if liq is not None else "Sıvı: N/A",
        f"Pompa: {rpm} RPM" if rpm is not None else "Pompa: N/A",
        f"CPU: {cpu:.1f}°C" if cpu is not None else "CPU: N/A",
        f"GPU: {gpu:.1f}°C" if gpu is not None else "GPU: N/A",
        f"Profil: {prof_label} | Sağlık: %{state.health_score} ({state.health_status_label})",
    ]
    if state.game_mode_active:
        lines.append(f"Oyun Modu: Aktif ({state.active_game_name})")
    if state.turbo_remaining_sec > 0:
        lines.append(f"Turbo %100: {state.turbo_remaining_sec}s kaldı")
    if state.emergency_reason:
        lines.append(f"UYARI: {state.emergency_reason}")

    return {
        "text": text,
        "tooltip": "\n".join(lines),
        "class": css_class,
        "percentage": state.target_fan_duty or 0,
    }


def build_status_line(state: Optional[DaemonState]) -> str:
    """Compact single-line plain text output ideal for KDE Plasma Command Output widget."""
    if state is None:
        return "NZXT: Servis Pasif"
    k = state.snapshot.kraken
    liq = f"{k.liquid_temp_c:.1f}°C" if k and k.liquid_temp_c is not None else "--°C"
    rpm = f"{k.pump_rpm} RPM" if k and k.pump_rpm is not None else "-- RPM"
    if state.pump_stall_detected:
        return f"ACİL POMPA 0 RPM | Sıvı {liq}"
    if state.emergency_active:
        return f"ACİL %100 | Sıvı {liq} | {rpm}"
    if state.turbo_remaining_sec > 0:
        return f"TURBO | Sıvı {liq} | {rpm}"
    return f"Sıvı {liq} | {rpm}"


def generate_support_bundle(
    config_path: Optional[Path] = None,
    state_path: Optional[Path] = None,
    mock: bool = False,
) -> str:
    """Create a clean, anonymized Markdown diagnostic report for troubleshooting."""
    cfg_file = resolve_config_path(config_path)
    cfg = load_config(cfg_file)
    state = None if mock else read_fresh_daemon_state(state_path)
    drivers = inspect_kernel_drivers()
    ver_status = check_liquidctl_version()

    lines = [
        f"# NZXT Control Tanılama Raporu (v{__version__})",
        f"- Tarih: `{time.strftime('%Y-%m-%d %H:%M:%S')}`",
        f"- Çekirdek: `{platform.platform()}`",
        f"- Python: `{platform.python_version()}`",
        f"- liquidctl: `{ver_status.message}`",
        f"- Yapılandırma: `{cfg_file}` (Profil: `{cfg.active_profile}`, Pompa: `{cfg.pump_mode}`)",
        f"- Daemon: `{'Aktif (PID ' + str(state.daemon_pid) + ')' if state else 'Pasif / Okunamadı'}`",
        "",
        "## Çekirdek Sürücüleri",
    ]
    if drivers:
        for drv in drivers:
            lines.append(f"- UYARI: `{drv.module_name}` yüklü (HID: `{', '.join(drv.bound_devices) or 'yok'}`)")
    else:
        lines.append("- Çakışan çekirdek sürücüsü yok.")

    lines.append("")
    lines.append("## Donanım ve Sensör Durumu")
    if state is not None:
        k = state.snapshot.kraken
        s = state.snapshot.smart_device
        lines.append(f"- Sağlık Skoru: `%{state.health_score}` ({state.health_status_label})")
        if k:
            lines.append(f"- Kraken: `{k.description}` | Sıvı=`{k.liquid_temp_c}°C` | Pompa=`{k.pump_rpm} RPM (%{k.pump_duty_pct})`")
        if s:
            fans_txt = ", ".join(f"{f.name}={f.rpm} RPM (%{f.duty_pct})" for f in s.fans)
            lines.append(f"- Smart Device V2: `{s.description}` | {fans_txt}")
        lines.append(
            f"- Sistem: CPU=`{state.system_temps.cpu_temp_c}°C ({state.system_temps.cpu_source})`, "
            f"GPU=`{state.system_temps.gpu_temp_c}°C ({state.system_temps.gpu_name or state.system_temps.gpu_error})`"
        )
        if state.health_issues:
            lines.append("- Aktif Uyarılar:")
            for issue in state.health_issues:
                lines.append(f"  - {issue}")
    else:
        client = MockLiquidctlClient() if mock else LiquidctlClient()
        snap = client.get_status()
        sys_t = read_system_temps()
        lines.append(f"- Doğrudan okuma: `{'OK' if snap.ok else snap.error}`")
        lines.append(f"- Sistem: CPU=`{sys_t.cpu_temp_c}°C`, GPU=`{sys_t.gpu_temp_c}°C`")

    return "\n".join(lines) + "\n"


def handle_cli_args(argv: list[str]) -> Optional[int]:
    """Handle non-GUI CLI flags. Returns exit code if handled, else None to launch GUI."""
    cli_flags = {
        "--status-json",
        "--status-line",
        "--set-profile",
        "--set-rgb-preset",
        "--turbo",
        "--cancel-turbo",
        "--reinit-usb",
        "--calibrate-fan",
        "--support-bundle",
        "--check",
    }
    if not any(arg in cli_flags or arg.split("=")[0] in cli_flags for arg in argv):
        return None

    parser = argparse.ArgumentParser(description="NZXT Control CLI")
    parser.add_argument("--config", type=Path, default=None)
    parser.add_argument("--state-path", type=Path, default=None)
    parser.add_argument("--mock", action="store_true")
    parser.add_argument("--status-json", action="store_true", help="Waybar/Polybar JSON durumu")
    parser.add_argument("--status-line", action="store_true", help="KDE Plasma Command Output tek satır durumu")
    parser.add_argument("--set-profile", choices=list(BUILTIN_PROFILES.keys()), help="Soğutma profilini değiştir")
    parser.add_argument("--set-rgb-preset", choices=list(RGB_PRESETS.keys()), help="RGB temasını değiştir")
    parser.add_argument("--turbo", type=int, metavar="SANIYE", help="Belirtilen saniye boyunca Turbo %%100 aç")
    parser.add_argument("--cancel-turbo", action="store_true", help="Aktif Turbo modunu iptal et")
    parser.add_argument("--reinit-usb", action="store_true", help="USB HID cihazlarını yeniden başlat")
    parser.add_argument("--calibrate-fan", choices=list(SMART_FAN_CHANNELS), help="Kanal için güvenli PWM Min-Start kalibrasyonu yap")
    parser.add_argument("--support-bundle", action="store_true", help="Markdown tanılama raporu üret")
    parser.add_argument("--check", action="store_true", help="Sistem ve çekirdek sürücü tanılaması")
    args = parser.parse_args(argv)

    if args.check:
        from .daemon import run_diagnostics

        cfg = load_config(args.config)
        client: LiquidctlClient = (
            MockLiquidctlClient()
            if args.mock
            else LiquidctlClient(
                kraken_match=cfg.kraken_match,
                smart_device_match=cfg.smart_device_match,
                smart_device_channel=cfg.smart_device_channel,
            )
        )
        return run_diagnostics(client)

    if args.status_json:
        state = read_fresh_daemon_state(args.state_path)
        print(json.dumps(build_waybar_payload(state), ensure_ascii=False))
        return 0

    if args.status_line:
        state = read_fresh_daemon_state(args.state_path)
        print(build_status_line(state))
        return 0

    if args.calibrate_fan:
        state = None if args.mock else read_fresh_daemon_state(args.state_path)
        if state is not None:
            cmd_path = resolve_command_path(args.state_path.parent if args.state_path else None)
            ok = send_daemon_command(
                "calibrate_fan",
                {"channel": args.calibrate_fan, "settle_sec": 2.0},
                command_path=cmd_path,
            )
            print(
                f"{args.calibrate_fan.upper()} kalibrasyon komutu arka plan servisine "
                f"{'iletildi (~12sn içinde tamamlanır; olay günlüğünden izleyebilirsiniz)' if ok else 'iletilemedi'}."
            )
            return 0 if ok else 1

        cfg = load_config(args.config)
        cal_client: LiquidctlClient = (
            MockLiquidctlClient()
            if args.mock
            else LiquidctlClient(
                kraken_match=cfg.kraken_match,
                smart_device_match=cfg.smart_device_match,
                smart_device_channel=cfg.smart_device_channel,
            )
        )
        res = cal_client.calibrate_fan_min_start(args.calibrate_fan, settle_sec=0.0 if args.mock else 2.0)
        print(res.message)
        if res.success:
            cfg.fan_channels[args.calibrate_fan].min_duty = res.recommended_min_duty
            save_config(cfg, args.config)
        return 0 if res.success else 1

    if args.support_bundle:
        print(generate_support_bundle(args.config, args.state_path, mock=args.mock))
        return 0

    if args.turbo is not None:
        cmd_path = resolve_command_path(args.state_path.parent if args.state_path else None)
        clamped_sec = max(10, min(1800, args.turbo))
        ok = send_daemon_command("turbo", {"duration_sec": clamped_sec}, command_path=cmd_path)
        print(f"Turbo %100 ({clamped_sec}sn) komutu {'iletildi' if ok else 'iletilemedi'}.")
        return 0 if ok else 1

    if args.cancel_turbo:
        cmd_path = resolve_command_path(args.state_path.parent if args.state_path else None)
        ok = send_daemon_command("cancel_turbo", {}, command_path=cmd_path)
        print(f"Turbo iptal komutu {'iletildi' if ok else 'iletilemedi'}.")
        return 0 if ok else 1

    if args.reinit_usb:
        cmd_path = resolve_command_path(args.state_path.parent if args.state_path else None)
        ok = send_daemon_command("reinit_usb", {}, command_path=cmd_path)
        print(f"USB yeniden başlatma komutu {'iletildi' if ok else 'iletilemedi'}.")
        return 0 if ok else 1

    if args.set_profile or args.set_rgb_preset:
        state = read_fresh_daemon_state(args.state_path)
        target_cfg = Path(state.config_path) if state and state.config_path else args.config
        cfg = load_config(target_cfg)
        if args.set_profile:
            cfg.apply_profile(args.set_profile)
        if args.set_rgb_preset:
            cfg.rgb = copy.deepcopy(RGB_PRESETS[args.set_rgb_preset][1])
        saved = save_config(cfg, target_cfg)
        if state:
            signal_daemon_reload(state.daemon_pid)
        print(f"Güncellendi ve kaydedildi: {saved}")
        return 0

    return None
