# NZXT Kraken X & Smart Device V2 Kontrol Arayüzü (Arch Linux)

Arch Linux üzerinde **NZXT Kraken X** (X42/X52/X62/X72 ve X53/X63/X73) sıvı soğutucu ile **NZXT Smart Device V2** fan kontrolcüsü için `liquidctl` tabanlı, sade, hafif ve çok katmanlı failsafe korumalı izleme/kontrol uygulaması.

## Özellikler ve Güvenlik Mimarisi

- **Canlı Donanım İzleme (Sol Panel):**
  - **Sıvı sıcaklığı (°C)**, **pompa RPM / görev %**, **Smart Device V2 fan hızları** ve **dahili kasa ses sensörü (dB)** (`liquidctl --json status`).
  - **CPU sıcaklığı** (`psutil` + `/sys/class/hwmon` yedeği) ve **GPU sıcaklığı** (NVIDIA `nvidia-smi` + AMD `amdgpu` / `hwmon` otomatik desteği).
  - Cihaz bulunamaması, izin hatası veya sürücü çakışması durumunda uygulama çökmez; net bir uyarı bandı gösterir.
- **5 Sekmeli Kontrol Merkezi (Sağ Panel + Zengin Sistem Tepsisi):**
  - **Eğri & Profil:** Tek tıkla **Sessiz / Dengeli / Performans** seçimi (`Ctrl+1/2/3`), canlı sıvı sıcaklığı işaretçili eğri grafiği ve üst barda **Turbo %100 (5 dk)** (`Ctrl+T`).
  - **Fan & Pompa:** Kraken pompa için korumalı donanım eğrisi veya sabit hız (`%40–%100`, `40°C`'de daima `%100`); Smart Device V2 için senkronize veya bağımsız **`Fan 1 / Fan 2 / Fan 3`** (özel isim, **Sıvı / GPU / CPU** sensör kaynağı seçimi, sabit hız veya eğri + ofset ve fiziksel fan bulmak için **Tanı 5sn** butonu).
  - **RGB & Işıklar:** Kraken X (`Halka`, `Logo`, `Senkronize`) ve Smart Device V2 (`LED 1`, `LED 2`, `Senkronize`) için 29 `liquidctl` efekti, **Tekil LED Boyama Editörü (Kraken 8 LED / Smart Device V2 40 LED'e kadar)**, hız/yön/parlaklık, 6 hazır tema, **canlı Sıvı / CPU / GPU sıcaklığına duyarlı RGB** ve acil durumda (`>40°C` / `0 RPM`) kasayı kırmızı yakma!
  - **Grafik & Sağlık:** Canlı çoklu zaman serisi grafiği (Sıvı/CPU/GPU/Fan), **Genişletilmiş PC İzleme** (CPU %/MHz, GPU %/MHz/W/VRAM, RAM, Disk, Ağ) + **Sistem Özellikleri (Specs)**, `%0–%100` Sağlık Skoru, `dT/dt` ısınma hızı, fan durma & pompa aşınma tespiti, CPU–Sıvı ΔT macun/montaj analizi, donmuş sensör kurtarma, Min/Ort/Maks oturum istatistikleri, CSV kayıt, Olay Günlüğü, tek-tık `USB Yeniden Başlat` ve Markdown Tanılama Raporu.
  - **Otomasyon:** **Uygulama Bazlı Çoklu Profil (App Sync)** (her uygulama/oyun için ayrı soğutma + RGB teması), **Otomatik Oyun Modu**, **Gece Modu** zamanlayıcısı, **Akıllı Oyun DND + Sesli Acil Alarm**, test bildirimi, XDG Autostart, özel isimlendirilebilir profiller ve JSON dışa/içe aktarma + `.bak` otomatik kurtarma.
  - **Mini Mod (`Ctrl+M`), Canlı Tepsi Simgesi & Waybar:** Sürüklenebilir, her zaman üstte kompakt **Mini Mod** penceresi, tepside canlı sıvı sıcaklığı/profil/RGB/Turbo menüsü ve `extras/waybar-module.jsonc` ile sıfır USB yüküyle Waybar entegrasyonu.
- **6 Katmanlı Stabilite, Donanım Sağlığı ve Failsafe:**
  1. **Asla %0'a inmez:** Pompa alt sınırı `%40`, fan alt sınırı `%30` donanım ve yazılım seviyesinde kilitlidir.
  2. **Çoklu Acil Durum Koruması + Oyun İçi Bildirim:**
     - Sıvı sıcaklığı `>40°C` olursa tüm fan ve pompa gecikmesiz anlık okumayla `%100`'e çekilir (`38°C` histerezis) + `notify-send` kritik bildirimi gönderilir.
     - **Pompa `0 RPM` (durma/arıza)** algılanırsa anında `%100` acil durum + kritik masaüstü bildirimi.
     - **Kör Uçuş Koruması:** Üst üste `3` okuma hatasında otomatik `liquidctl initialize all` denenir ve fanlar güvenli `%90–%100` hızına çekilir.
     - **İkincil CPU Yedeği:** Kraken sensörü okunamıyorsa CPU `>= 85°C` olduğunda fanlar `%100` yapılır.
  3. **Fan Hunting Önleyici Asimetrik Sönümleme:** `31.9°C ↔ 32.0°C` gibi küçük dalgalanmalarda hareketli ortalama + `>=%2` ölü bant (deadband) ile USB yazma trafiği ~%95 azaltılır; gerçek ısınma sıçramalarında (`>+0.6°C`) ve `>40°C` acil durumda gecikmesiz tepki verir.
  4. **Tek-Yazıcı Mimari (`/run/nzxt-control/state.json`):** `systemd` servisi aktifken USB HID ile **yalnızca servis** konuşur; GUI veriyi `state.json` üzerinden sıfır USB yüküyle okur, ayar değişikliklerini config + `SIGHUP` ile iletir. Kilit dosyası `/run/nzxt-control/liquidctl.lock` üzerinde tutulur.
  5. **Uyku / Uyanma (`Suspend / Resume`) Koruması:** `/usr/lib/systemd/system-sleep/nzxt-control-resume` kancası ve daemon içi saat sıçraması tespiti ile uyanma sonrası `liquidctl initialize all` ve eğriler otomatik geri yüklenir.
  6. **`systemd` Watchdog (`Type=notify`, `WatchdogSec=30`) & Çekirdek Sürücü Tanılama:** Servis kilitlenirse 30 saniyede otomatik yeniden başlatılır; `nzxt_smart2` / `nzxt_kraken2` çekirdek sürücüsü çakışmaları `--check` ve GUI üzerinden bildirilir.

## Klasör Yapısı

```text
.
├── config/
│   └── default-config.json              # Varsayılan güvenli profil ve eğri yapılandırması
├── modprobe/
│   └── nzxt-liquidctl-blacklist.conf    # İsteğe bağlı nzxt_smart2 / nzxt_kraken2 kara liste dosyası
├── scripts/
│   ├── apply-safe-defaults.sh           # Açılış ve uyanmada güvenli eğri uygulayan failsafe betiği
│   ├── nzxt-control-sleep.sh            # systemd-sleep uyku/uyanma kurtarma kancası
│   └── install-arch.sh                  # Arch Linux tek adım kurulum betiği
├── src/nzxt_control/
│   ├── config.py                        # Profil ve JSON yapılandırma yönetimi
│   ├── safety.py                        # Alt sınır (%40/%30), >40°C, 0 RPM, kör uçuş ve CPU yedeği
│   ├── sensors.py                       # CPU (psutil/hwmon) ve GPU (nvidia-smi) sensör okuyucu
│   ├── liquidctl_client.py              # liquidctl --json status ayrıştırıcı ve HID kilitli istemci
│   ├── state.py                         # Tek-yazıcı /run/nzxt-control/state.json IPC modülü
│   ├── sdnotify.py                      # Bağımlılıksız systemd sd_notify & Watchdog istemcisi
│   ├── diagnostics.py                   # nzxt_smart2 / nzxt_kraken2 çekirdek sürücü kontrolü
│   ├── notifications.py                 # Kritik masaüstü bildirimi (notify-send)
│   ├── daemon.py                        # systemd arka plan kontrol ve failsafe servisi
│   └── gui/                             # PyQt6 tek ekranlı arayüz ve eğri grafiği
├── systemd/
│   └── nzxt-control.service             # Type=notify + WatchdogSec=30 arka plan servisi
├── udev/
│   └── 71-nzxt-liquidctl.rules          # Root olmadan USB HID erişim kuralları
├── tests/                               # Birim testleri
├── requirements.txt
└── pyproject.toml
```

## Arch Linux Kurulumu

### 1. Sistem Bağımlılıklarını Kurun

```bash
sudo pacman -S liquidctl python-pyqt6 python-psutil libnotify
```

*(İsteğe bağlı olarak Python sanal ortamı için: `pip install -r requirements.txt`)*

### 2. Temiz Kurulum (`/opt/nzxt-control` — Sistem Python'unu Kirletmez)

`install-arch.sh` betiği `pip --break-system-packages` kullanmaz; uygulamayı `/opt/nzxt-control` altına kurarak doğrudan `pacman`'in yönettiği `python-pyqt6` ve `python-psutil` paketlerini kullanır (`pacman -Syu` güncellemelerinde bozulmaz):

```bash
git clone https://github.com/kayradivrik/liquidgui.git
cd liquidgui
sudo bash scripts/install-arch.sh
```

`nzxt_smart2` / `nzxt_kraken2` çekirdek modülleri ile HID çakışması yaşıyorsanız kara listeyi de otomatik eklemek için:

```bash
sudo bash scripts/install-arch.sh --blacklist-kernel-drivers
```

*(İsteğe bağlı olarak doğrudan Arch paketi oluşturup `pacman` ile yönetmek için: `cd packaging && makepkg -si`)*

*(Kaldırmak için: `sudo bash scripts/uninstall-arch.sh`)*

## Kullanım

```bash
# Sistem ve çekirdek sürücüsü tanılaması:
nzxt-control --check

# GUI uygulamasını açma:
nzxt-control

# Doğrudan sistem tepsisinde başlatma (otomatik başlangıç için ideal):
nzxt-control --minimized

# Waybar / Polybar JSON durumu (sıfır USB yükü — state.json okur):
nzxt-control --status-json

# Terminalden / Hyprland kısayolundan hızlı kontrol:
nzxt-control --set-profile performance
nzxt-control --set-rgb-preset cyberpunk
nzxt-control --turbo 300
nzxt-control --support-bundle

# Fiziksel donanım olmadan simülasyon modunda test etme:
PYTHONPATH=src python3 -m nzxt_control --mock

# Arka plan servisini ve Watchdog durumunu izleme:
systemctl status nzxt-control.service
journalctl -u nzxt-control.service -f
```

## Testleri Çalıştırma

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## Lisans

MIT
