#!/usr/bin/env bash
# systemd-sleep kancası: Uyku/hazırda bekletme (suspend/hibernate) dönüşünde
# NZXT Kraken X ve Smart Device V2 USB aygıtlarını yeniden başlatır ve eğrileri geri yükler.
# Kurulum yeri: /usr/lib/systemd/system-sleep/nzxt-control-resume

set -euo pipefail

PHASE="${1:-}"
ACTION="${2:-}"

if [[ "${PHASE}" == "post" ]]; then
    # USB HID aygıtlarının uyanma sonrası kernel tarafından tekrar tanınması için kısa bekleme
    sleep 2

    # Tek-yazıcı mimarisi: Arka plan servisi aktifse doğrudan SIGUSR1 ile kurtar
    # (aynı anda iki `liquidctl initialize all` sürecinin USB'de çarpışmasını önler).
    if systemctl is-active --quiet nzxt-control.service; then
        systemctl kill -s SIGUSR1 nzxt-control.service || true
    elif [[ -x /usr/local/bin/nzxt-apply-safe-defaults ]]; then
        /usr/local/bin/nzxt-apply-safe-defaults || true
    elif [[ -x /usr/bin/nzxt-apply-safe-defaults ]]; then
        /usr/bin/nzxt-apply-safe-defaults || true
    fi
fi
