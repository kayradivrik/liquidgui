<div align="center">

# liquidgui — NZXT Control for Arch Linux

**NZXT Kraken X** sıvı soğutucular ve **NZXT Smart Device V2** için `liquidctl` tabanlı, **PyQt6** arayüzlü, çok katmanlı **failsafe** korumalı izleme, fan/pompa ve RGB kontrol uygulaması.

[![CI](https://github.com/kayradivrik/liquidgui/actions/workflows/ci.yml/badge.svg)](https://github.com/kayradivrik/liquidgui/actions/workflows/ci.yml)
![Platform](https://img.shields.io/badge/Arch%20Linux-1793D1?logo=archlinux&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![UI](https://img.shields.io/badge/GUI-PyQt6-41CD52?logo=qt&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-64748b)

<br/>

<img src="docs/preview.jpg" alt="NZXT Control Arch Linux Arayüz Önizlemesi" width="940" />

</div>

---

## Neden liquidgui?

NZXT'nin resmi CAM yazılımı Linux'ta çalışmaz ve arka planda yüksek bellek ile bulut telemetrisi kullanır. **liquidgui**, Arch Linux üzerinde sıfır telemetri, yerel `systemd` Watchdog koruması ve donanım seviyesinde güvenli pompa eğrileriyle **%100 yerli ve kararlı** bir çözüm sunar.

### Öne Çıkan Özellikler

| Alan | Özellikler |
| :--- | :--- |
| **Canlı İzleme** | `liquidctl --json status` ile **sıvı sıcaklığı (°C)**, **pompa RPM/%**, **Smart Device V2 fan kanalları** ve **dahili kasa sesi (dB)**; ayrıca **CPU** (`psutil`/`hwmon`), **GPU** (NVIDIA `nvidia-smi` + AMD `amdgpu` hwmon), **RAM**, **Disk**, **Ağ** ve **Sistem Özellikleri**. |
| **Fan & Pompa Kontrolü** | Tek tık **Sessiz / Dengeli / Performans** profilleri (`Ctrl+1/2/3`), **fareyle sürükle-bırak Bezier eğri editörü**, **Turbo %100 (5 dk)** (`Ctrl+T`), bağımsız **`Fan 1/2/3`** kontrolü (özel isim, **Sıvı/GPU/CPU** sensör kaynağı, ofset/sabit hız, güvenli **PWM Min-Start Kalibrasyonu** ve **Tanı 5sn** testi). |
| **RGB & Işık Stüdyosu** | Kraken X (`Halka`, `Logo`, `Senkronize`) ve Smart Device V2 (`LED 1`, `LED 2`, `Senkronize`) için **29 efekt**, **Tekil LED Boyama Editörü** (Kraken 8 LED / Smart Device V2 **40 LED'e kadar** + Gradyan & Gökkuşağı), 6 hazır tema, **canlı Sıvı/CPU/GPU sıcaklığına duyarlı RGB** ve acil durumda tüm kasayı kırmızı yakma. |
| **Otomasyon & Oyun** | **App Sync** (uygulama/oyun bazlı ayrı soğutma + RGB profili), **Otomatik Oyun Modu** (Steam/Proton/Lutris/`gamescope`), **Gece Modu** zamanlayıcısı, **Akıllı Oyun DND + Sesli Acil Alarm**, **Mini Mod** (`Ctrl+M`) yüzen pencere, canlı **Sistem Tepsisi** simgesi ve sıfır USB yüküyle **Waybar** entegrasyonu. |
| **Tanılama & Kayıt** | Canlı çoklu zaman serisi grafiği, `%0–%100` **Sağlık Skoru**, `dT/dt` ısınma hızı, CPU–Sıvı `ΔT` macun/montaj analizi, oturum Min/Ort/Maks istatistikleri, CSV kayıt, Olay Günlüğü, `.bak` otomatik kurtarma ve JSON dışa/içe aktarma. |

---

## Donanım & `liquidctl` Uyumluluk Matrisi

> Desteklenen `liquidctl` sürüm aralığı: **`v1.12.0 – v1.x`** (`nzxt-control --check` kurulu sürümü ve `--json status` uyumluluğunu otomatik kontrol eder).

| Donanım Modeli | USB ID (udev) | Desteklenen Özellikler | Durum |
| :--- | :--- | :--- | :--- |
| **NZXT Kraken X3** (`X53 / X63 / X73` & RGB) | `1e71:2007`, `1e71:2014` | Sıvı °C, Pompa RPM/%, Donanım pompa eğrisi (`40°C → %100`), Halka (8 LED) + Logo RGB | Destekleniyor |
| **NZXT Kraken X2** (`X42 / X52 / X62 / X72`) | `1e71:170e` | Sıvı °C, Pompa RPM/%, Dahili fan eğrisi, Halka (8 LED) + Logo RGB | Destekleniyor |
| **NZXT Smart Device V2** (H510i / H710i / H210i vb.) | `1e71:2006`, `1e71:200d`, `1e71:200f` | Bağımsız `Fan 1/2/3` PWM/DC + Kalibrasyon + Tanıma, `LED 1/2` (40 LED'e kadar), Dahili ses sensörü (`dB`) | Doğrulandı (`200f`) |

---

## Çok Katmanlı Güvenlik (Failsafe) Mimarisi

> [!IMPORTANT]
> Uygulama kapansa, GUI çökse veya işletim sistemi donma yaşasa bile pompa ve fanlar **asla `%0`'a inmez**.

1. **Sert Donanım & Yazılım Alt Sınırları:** Pompa daima `>= %40`, fanlar daima `>= %30` aralığında kilitlidir. Sabit pompa modunda bile Kraken belleğine korumalı hibrit donanım eğrisi (`20°C–38°C sabit, 40°C → %100`) yazılır.
2. **Gecikmesiz Acil Durum (`>40°C` & `0 RPM`):** Sıvı sıcaklığı `40°C` üstüne çıktığında veya pompa `0 RPM` raporladığında (yumuşatma filtresi beklemeden) tüm fanlar ve pompa anında `%100` hızına çekilir, masaüstü kritik uyarısı + sesli alarm + kırmızı RGB tetiklenir (`38°C` histerezis).
3. **Kör Uçuş & İkincil Korumalar:** Üst üste 3 sensör hatasında otomatik `liquidctl initialize all` denenir ve fanlar `%90–%100` güvenli hıza alınır; Kraken sensörü yoksa CPU `>= 85°C` yedeği, yüksek GPU ısısında (`>= 83°C`) kasa fan tabanı, fan durmasında (`0 RPM`) diğer fanlara `+%25` telafi ve donmuş sensörde otomatik USB kurtarma devreye girer.
4. **Tek-Yazıcı Mimari & `systemd` Watchdog:** USB HID ile yalnızca arka plan servisi konuşur (`Type=notify`, `WatchdogSec=30`). GUI canlı veriyi `/run/nzxt-control/state.json` üzerinden sıfır USB çakışmasıyla okur.
5. **Uyku / Uyanma (`Suspend / Resume`) Koruması:** `/usr/lib/systemd/system-sleep/nzxt-control-resume` kancası ve daemon içi saat sıçraması tespiti ile uyanma sonrası cihazlar, eğriler ve RGB otomatik geri yüklenir.

---

## Arch Linux Kurulumu

### 1. Sistem Paketlerini Kurun

```bash
sudo pacman -S liquidctl python-pyqt6 python-psutil libnotify
```

### 2. Temiz Kurulum (`/opt/nzxt-control` — Sistem Python'unu Kirletmez)

`install-arch.sh` betiği `pip --break-system-packages` kullanmaz; uygulamayı `/opt/nzxt-control` altına kurarak doğrudan `pacman` paketlerini kullanır ve `pacman -Syu` güncellemelerinde bozulmaz:

```bash
git clone https://github.com/kayradivrik/liquidgui.git
cd liquidgui
sudo bash scripts/install-arch.sh
```

> [!TIP]
> Güncel Arch çekirdeklerinde dahili `nzxt_smart2` / `nzxt_kraken2` modülleri Smart Device V2 üzerinde `liquidctl` ile HID çakışması oluşturabilir. Kurulumu şu bayrakla yapıp yeniden başlatmanız önerilir:
> ```bash
> sudo bash scripts/install-arch.sh --blacklist-kernel-drivers
> sudo reboot
> ```

**Alternatif — Yerel Arch Paketi (`PKGBUILD`):**

```bash
cd packaging && makepkg -si
sudo systemctl enable --now nzxt-control.service
```

*(Kaldırmak için: `sudo bash scripts/uninstall-arch.sh`)*

---

## Kullanım & CLI

```bash
# Sistem, donanım ve çekirdek sürücüsü tanılaması
nzxt-control --check

# Masaüstü arayüzünü aç
nzxt-control

# Doğrudan sistem tepsisinde başlat (XDG Autostart için)
nzxt-control --minimized

# Fiziksel donanım olmadan simülasyon modunda önizle
PYTHONPATH=src python3 -m nzxt_control --mock

# Waybar / Polybar JSON çıkışı (sıfır USB yükü — state.json okur)
nzxt-control --status-json

# KDE Plasma Command Output tek satır çıkışı (sıfır USB yükü)
nzxt-control --status-line

# Fan kanalı için güvenli minimum kalkış (PWM Min-Start) kalibrasyonu
nzxt-control --calibrate-fan fan1

# Terminalden / kısayoldan anında kontrol
nzxt-control --set-profile performance
nzxt-control --set-rgb-preset cyberpunk
nzxt-control --turbo 300
nzxt-control --support-bundle
```

### KDE Plasma Panel & Sistem Tepsisi Entegrasyonu

1. **Canlı Sıvı Sıcaklığı Tepsi Simgesi (Önerilen):**
   - **Otomasyon** sekmesinden **XDG Autostart** kutucuğunu açın (`nzxt-control --minimized`).
   - KDE Sistem Tepsisi ayarlarında (**Sistem Tepsisi Yapılandır → Öğeler**) `NZXT Control` girdisini **"Her zaman göster"** yapın — anlık sıvı sıcaklığı ve renkli sağlık halkası panelde sürekli görünür, sağ tıkla profil/RGB/Turbo değiştirilebilir.
2. **KDE Panel Metin Widget'ı (İsteğe Bağlı):**
   - KDE Store'dan **Command Output** widget'ını panele ekleyip komut olarak şunu verin (`2 sn` aralıkla, sıfır USB yükü):
     ```bash
     nzxt-control --status-line
     ```

### Waybar Entegrasyonu (Hyprland / Sway)

Hazır şablon [extras/waybar-module.jsonc](extras/waybar-module.jsonc) dosyasındadır:

```jsonc
"custom/nzxt": {
  "exec": "nzxt-control --status-json",
  "return-type": "json",
  "interval": 2,
  "on-click": "nzxt-control",
  "on-click-right": "nzxt-control --turbo 300",
  "on-click-middle": "nzxt-control --cancel-turbo"
}
```

### Klavye Kısayolları

| Kısayol | İşlev |
| :--- | :--- |
| `Ctrl+1` / `Ctrl+2` / `Ctrl+3` | Sessiz / Dengeli / Performans profili |
| `Ctrl+T` | Turbo %100 (5 dk) başlat / iptal et |
| `Ctrl+M` | Mini Mod yüzen pencereyi aç / kapat |
| `Ctrl+L` | Tüm RGB aydınlatmayı aç / kapat |
| `Ctrl+S` | Aktif eğriyi uygula ve kaydet |

---

## Klasör Yapısı

```text
.
├── .github/workflows/ci.yml             # Otomatik birim test & sözdizimi CI
├── config/default-config.json           # Varsayılan güvenli profil & RGB ayarları
├── docs/preview.jpg                     # Arayüz önizleme görseli
├── extras/waybar-module.jsonc           # Hazır Arch Waybar modülü
├── modprobe/nzxt-liquidctl-blacklist.conf
├── packaging/
│   ├── PKGBUILD                         # Yerel Arch makepkg paketi
│   ├── nzxt-control.install             # Pacman kurulum/kaldırma kancası
│   └── nzxt-control.desktop             # Masaüstü uygulama başlatıcısı
├── scripts/
│   ├── apply-safe-defaults.sh           # Açılış & uyanma failsafe betiği
│   ├── nzxt-control-sleep.sh            # systemd-sleep uyanma kancası
│   ├── install-arch.sh                  # Temiz /opt/nzxt-control kurulumu
│   └── uninstall-arch.sh                # Temiz kaldırma betiği
├── src/nzxt_control/
│   ├── automation.py                    # App Sync, GameMode, Gece Modu, Turbo
│   ├── autostart.py                     # XDG Autostart yöneticisi
│   ├── cli.py                           # Waybar JSON & terminal komutları
│   ├── config.py                        # Profiller, .bak kurtarma, dışa/içe aktar
│   ├── daemon.py                        # Tek-yazıcı systemd failsafe servisi
│   ├── diagnostics.py                   # nzxt_smart2 / nzxt_kraken2 kontrolü
│   ├── health.py                        # Sağlık skoru, dT/dt, fan durma, CSV, log
│   ├── liquidctl_client.py              # HID kilitli liquidctl & RGB istemcisi
│   ├── notifications.py                 # Akıllı DND & sesli kritik bildirim
│   ├── rgb.py                           # 29 efekt, 40 LED & termal renk motoru
│   ├── safety.py                        # %40/%30 alt sınır, >40°C & asimetrik filtre
│   ├── sdnotify.py                      # Bağımlılıksız systemd Watchdog istemcisi
│   ├── sensors.py                       # CPU/GPU (NVIDIA+AMD)/RAM/Disk/Ağ/Specs
│   ├── state.py                         # /run/nzxt-control/state.json & command.json
│   └── gui/                             # Sade mat PyQt6 arayüzü & Mini Mod
├── systemd/nzxt-control.service         # Type=notify + WatchdogSec=30 servisi
├── udev/71-nzxt-liquidctl.rules         # Root olmadan USB HID erişim kuralları
└── tests/                               # 46 otomatik birim testi
```

---

## Testler

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## Lisans

[MIT](LICENSE)
