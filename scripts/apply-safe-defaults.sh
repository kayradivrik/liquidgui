#!/usr/bin/env bash
# NZXT Kraken X & Smart Device V2 — Güvenli Başlangıç (Failsafe) Betiği
# Pompa hızı minimum %40, fan hızı minimum %30 olacak şekilde güvenli donanım eğrisi uygular.
# 40°C sıvı sıcaklığında pompa (ve varsa dahili fan) otomatik %100'e çıkar.

set -euo pipefail

LIQUIDCTL_BIN="${LIQUIDCTL_BIN:-$(command -v liquidctl || true)}"
KRAKEN_MATCH="${KRAKEN_MATCH:-Kraken}"
SMART_DEVICE_MATCH="${SMART_DEVICE_MATCH:-Smart Device V2}"
SMART_DEVICE_CHANNEL="${SMART_DEVICE_CHANNEL:-sync}"
SAFE_STARTUP_FAN_DUTY="${SAFE_STARTUP_FAN_DUTY:-40}"

if [[ -z "${LIQUIDCTL_BIN}" ]]; then
    echo "[HATA] liquidctl bulunamadı. Kurulum: sudo pacman -S liquidctl" >&2
    exit 1
fi

# Güvenlik alt sınırı kontrolü (asla %30 altına inmesin)
if (( SAFE_STARTUP_FAN_DUTY < 30 )); then
    SAFE_STARTUP_FAN_DUTY=30
fi

# Tek-yazıcı USB HID kilidi: daemon ile aynı kilit dosyasını paylaşarak USB çakışmasını önle
LOCK_FILE="/run/nzxt-control/liquidctl.lock"
if command -v flock >/dev/null 2>&1 && [[ -d /run/nzxt-control && -w /run/nzxt-control ]]; then
    exec 9>"${LOCK_FILE}"
    chmod 664 "${LOCK_FILE}" 2>/dev/null || true
    flock -w 10 9 || true
fi

echo "[nzxt-failsafe] Cihazlar başlatılıyor (liquidctl initialize all)..."
"${LIQUIDCTL_BIN}" initialize all || true

echo "[nzxt-failsafe] NZXT Kraken X pompa güvenli eğrisi uygulanıyor (min %40, 40°C -> %100)..."
if ! "${LIQUIDCTL_BIN}" --match "${KRAKEN_MATCH}" set pump speed 25 45 30 55 35 75 38 90 40 100; then
    echo "[UYARI] Kraken X pompa eğrisi uygulanamadı (cihaz bağlı olmayabilir)." >&2
fi

# Kraken X2 (X42/X52/X62/X72) modellerinde dahili fan kanalı varsa güvenli eğri uygula;
# Kraken X3 (X53/X63/X73) modellerinde bu kanal yoksa sessizce atla.
"${LIQUIDCTL_BIN}" --match "${KRAKEN_MATCH}" set fan speed 25 35 30 45 35 65 38 85 40 100 >/dev/null 2>&1 || true

echo "[nzxt-failsafe] NZXT Smart Device V2 (${SMART_DEVICE_CHANNEL}) güvenli başlangıç fan hızı: %${SAFE_STARTUP_FAN_DUTY}"
if ! "${LIQUIDCTL_BIN}" --match "${SMART_DEVICE_MATCH}" set "${SMART_DEVICE_CHANNEL}" speed "${SAFE_STARTUP_FAN_DUTY}"; then
    echo "[UYARI] Smart Device V2 fan hızı uygulanamadı (cihaz bağlı olmayabilir)." >&2
fi

echo "[nzxt-failsafe] Güvenli başlangıç ayarları tamamlandı."
