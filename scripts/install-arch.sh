#!/usr/bin/env bash
# Arch Linux temiz kurulum betiği (/opt/nzxt-control — sistem Python site-packages kirletmez!)
# pacman -Syu güncellemelerinden etkilenmez; sistemdeki python-pyqt6, python-psutil ve liquidctl paketlerini kullanır.
#
# Kullanım:
#   sudo bash scripts/install-arch.sh
#   sudo bash scripts/install-arch.sh --blacklist-kernel-drivers

set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
INSTALL_DIR="/opt/nzxt-control"
TARGET_USER="${SUDO_USER:-$USER}"
BLACKLIST_KERNEL=0

for arg in "$@"; do
    case "${arg}" in
        --blacklist-kernel-drivers)
            BLACKLIST_KERNEL=1
            ;;
        *)
            echo "Bilinmeyen parametre: ${arg}" >&2
            echo "Kullanım: sudo bash scripts/install-arch.sh [--blacklist-kernel-drivers]" >&2
            exit 1
            ;;
    esac
done

if [[ "${EUID}" -ne 0 ]]; then
    echo "Lütfen root yetkisiyle çalıştırın: sudo bash scripts/install-arch.sh" >&2
    exit 1
fi

echo "[1/7] Sistem bağımlılıkları kontrol ediliyor..."
MISSING_PKGS=()
command -v liquidctl >/dev/null 2>&1 || MISSING_PKGS+=("liquidctl")
python3 -c "import PyQt6" >/dev/null 2>&1 || MISSING_PKGS+=("python-pyqt6")
python3 -c "import psutil" >/dev/null 2>&1 || MISSING_PKGS+=("python-psutil")
command -v notify-send >/dev/null 2>&1 || MISSING_PKGS+=("libnotify")

if (( ${#MISSING_PKGS[@]} > 0 )); then
    echo "  [UYARI] Eksik Arch paketleri tespit edildi: ${MISSING_PKGS[*]}"
    echo "  Önerilen kurulum: sudo pacman -S ${MISSING_PKGS[*]}"
fi

echo "[2/7] Uygulama ${INSTALL_DIR} altına kuruluyor (pip kullanmadan, sistem Python'u temiz)..."
rm -rf "${INSTALL_DIR}/nzxt_control"
install -d -m755 "${INSTALL_DIR}"
cp -r "${REPO_DIR}/src/nzxt_control" "${INSTALL_DIR}/nzxt_control"
python3 -m compileall -q "${INSTALL_DIR}/nzxt_control"
chmod -R a+rX "${INSTALL_DIR}"

cat <<'EOF' > /usr/local/bin/nzxt-control
#!/usr/bin/env bash
export PYTHONPATH="/opt/nzxt-control${PYTHONPATH:+:$PYTHONPATH}"
exec /usr/bin/python3 -m nzxt_control "$@"
EOF
chmod 755 /usr/local/bin/nzxt-control

cat <<'EOF' > /usr/local/bin/nzxt-control-daemon
#!/usr/bin/env bash
export PYTHONPATH="/opt/nzxt-control${PYTHONPATH:+:$PYTHONPATH}"
exec /usr/bin/python3 -m nzxt_control.daemon "$@"
EOF
chmod 755 /usr/local/bin/nzxt-control-daemon

install -Dm644 "${REPO_DIR}/packaging/nzxt-control.desktop" /usr/share/applications/nzxt-control.desktop

echo "[3/7] udev kuralı yükleniyor..."
install -Dm644 "${REPO_DIR}/udev/71-nzxt-liquidctl.rules" /etc/udev/rules.d/71-nzxt-liquidctl.rules
udevadm control --reload-rules
udevadm trigger

echo "[4/7] Varsayılan yapılandırma ve failsafe başlangıç betiği kuruluyor..."
install -Dm755 "${REPO_DIR}/scripts/apply-safe-defaults.sh" /usr/local/bin/nzxt-apply-safe-defaults
install -d -m775 /etc/nzxt-control
if [[ ! -f /etc/nzxt-control/config.json ]]; then
    install -Dm664 "${REPO_DIR}/config/default-config.json" /etc/nzxt-control/config.json
fi
chown -R "${TARGET_USER}:wheel" /etc/nzxt-control
chmod 664 /etc/nzxt-control/config.json

echo "[5/7] systemd-sleep uyku/uyanma (suspend/resume) kancası kuruluyor..."
install -Dm755 "${REPO_DIR}/scripts/nzxt-control-sleep.sh" /usr/lib/systemd/system-sleep/nzxt-control-resume

echo "[6/7] Çekirdek sürücüsü (nzxt_smart2 / nzxt_kraken2) kontrol ediliyor..."
if [[ "${BLACKLIST_KERNEL}" -eq 1 ]]; then
    install -Dm644 "${REPO_DIR}/modprobe/nzxt-liquidctl-blacklist.conf" /etc/modprobe.d/nzxt-liquidctl-blacklist.conf
    echo "  -> /etc/modprobe.d/nzxt-liquidctl-blacklist.conf kuruldu (etkin olması için yeniden başlatma gerekir)."
elif [[ -d /sys/module/nzxt_smart2 || -d /sys/module/nzxt_kraken2 ]]; then
    echo "  [UYARI] Çekirdekte nzxt_smart2 veya nzxt_kraken2 modülü yüklü!"
    echo "  HID çakışmasını önlemek için kara listeye almak üzere şunu çalıştırabilirsiniz:"
    echo "    sudo bash scripts/install-arch.sh --blacklist-kernel-drivers"
else
    echo "  -> Çakışan çekirdek modülü algılanmadı."
fi

echo "[7/7] systemd Watchdog servisi kuruluyor ve başlatılıyor..."
install -Dm644 "${REPO_DIR}/systemd/nzxt-control.service" /etc/systemd/system/nzxt-control.service
systemctl daemon-reload
systemctl enable --now nzxt-control.service

echo ""
echo "Temiz kurulum tamamlandı! (${INSTALL_DIR})"
echo "  - Servis durumu : systemctl status nzxt-control.service"
echo "  - Tanılama testi: nzxt-control --check"
echo "  - Arayüzü aç    : nzxt-control"
echo "  - Tepside başlat: nzxt-control --minimized"
