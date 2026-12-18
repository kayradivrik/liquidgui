#!/usr/bin/env bash
# Arch Linux temiz kaldırma betiği (/opt/nzxt-control kurulumunu kaldırır; donanımı güvenli hızda bırakır).

set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
    echo "Lütfen root yetkisiyle çalıştırın: sudo bash scripts/uninstall-arch.sh" >&2
    exit 1
fi

echo "[1/4] Servis durduruluyor (donanım güvenli eğride bırakılıyor)..."
systemctl disable --now nzxt-control.service 2>/dev/null || true
rm -f /etc/systemd/system/nzxt-control.service
systemctl daemon-reload

echo "[2/4] Uyku kancası, başlatıcılar ve /opt/nzxt-control kaldırılıyor..."
rm -f /usr/lib/systemd/system-sleep/nzxt-control-resume
rm -f /usr/local/bin/nzxt-control /usr/local/bin/nzxt-control-daemon /usr/local/bin/nzxt-apply-safe-defaults
rm -f /usr/share/applications/nzxt-control.desktop
rm -rf /opt/nzxt-control

echo "[3/4] udev kuralı kaldırılıyor..."
rm -f /etc/udev/rules.d/71-nzxt-liquidctl.rules
udevadm control --reload-rules || true

echo "[4/4] Kaldırma tamamlandı."
echo "Not: /etc/nzxt-control/config.json ve varsa /etc/modprobe.d/nzxt-liquidctl-blacklist.conf korundu."
