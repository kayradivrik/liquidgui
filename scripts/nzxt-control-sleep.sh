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

    if [[ -x /usr/local/bin/nzxt-apply-safe-defaults ]]; then
        /usr/local/bin/nzxt-apply-safe-defaults || true
    elif [[ -x /usr/bin/nzxt-apply-safe-defaults ]]; then
        /usr/bin/nzxt-apply-safe-defaults || true
    fi

    # Arka plan servisi çalışıyorsa SIGUSR1 ile anında yeniden başlatma + eğri yükleme tetikle
    if systemctl is-active --quiet nzxt-control.service; then
        systemctl kill -s SIGUSR1 nzxt-control.service || true
    fi
fi
