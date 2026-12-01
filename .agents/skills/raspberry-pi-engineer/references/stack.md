# Стек проєкту

Знімок станом на 2026-12-01. Перед змінами звір репозиторій і стан потрібного хоста.

## Hardware і розподіл сервісів

| Inventory host | Плата / призначення | Конфігурація |
| --- | --- | --- |
| `rpi-pi4` | Raspberry Pi 4, хаб | SSH 7722; `pi-dashboard` на 3005, Uptime Kuma, Portainer/Dozzle/Beszel hubs; Changedetection і wishlist sync |
| `rpi-pi5` | Raspberry Pi 5, застосунки | SSH 22; контейнер `pi5-dashboard` на 8080 і `pi5-dashboard-host.service`; Home Assistant, Hermes; Portainer/Dozzle/Beszel agents; керована крива вентилятора |
| `rpi-zero` | Raspberry Pi Zero 2 W, дашборд і сенсори | SSH 22; `thermal-web.service` на 8080, BME280 та SPI вимкнено, Beszel agent; `common` і `docker_apps` пропускаються, а спільний `ping-reboot` підключається окремо |

Адреси — `ansible/raspberry/hosts`; налаштування — `group_vars/raspberry*.yml`. Docker defaults: користувач `pi`, UID/GID 1000, `/home/pi/docker`, timezone `Europe/Kiev`. Hermes усередині контейнера: UID/GID 10000 і state `/opt/data`.

Pi 4 і Pi 5 використовують Trixie arm64. На Pi 4 FAT-розділ змонтовано в `/boot/firmware`, ядро керується пакетом `linux-image-rpi-v8`. `enable_wifi: true` у Pi 4/5. Наявність NetworkManager на Zero сама по собі не вмикає роль Wi-Fi.

## Поточна розводка Zero

Джерело: `docs/thermal-camera.md`, `roles/thermal_cam/files/thermal_web.py`.

| Пристрій / контакт | Фізичний пін | BCM / функція |
| --- | --- | --- |
| BME280 VCC | 17 | 3.3 V |
| BME280 GND | 9 | GND |
| BME280 SCL | 23 | GPIO11 / SPI0 SCLK |
| BME280 SDA | 19 | GPIO10 / SPI0 MOSI |
| BME280 SDO | 21 | GPIO9 / SPI0 MISO |
| BME280 CSB | 24 | GPIO8 / SPI0 CE0 |

BME280: SPI, chip ID `0x60`, лише 3.3 V. Написи SCL/SDA на модулі не означають поточне I²C-підключення. GPIO Pi не є 5 V tolerant.

Камеру Pi Zero знято. Попередню реалізацію й спосіб відновлення дивись у розділі Camera archive в `docs/thermal-camera.md`. Розводка BME280 описує конфігурацію проєкту. Фактичну наявність і справність датчика перевіряй через `/health` і показники.

## Software і операції

- Speedtest Tracker (`lscr.io/linuxserver/speedtest-tracker`): стандартний логін `admin@example.com`, пароль `password`, якщо їх не змінювали в застосунку. Це публічні початкові дані, а не підтверджені поточні облікові дані Pi. У проєкті вебпорт `8765`; конфігурація — `ansible/raspberry/roles/docker_apps/tasks/docker_speedtest.yml`. Джерело: [LinuxServer Application Setup](https://docs.linuxserver.io/images/docker-speedtest-tracker/#application-setup), перевірено 2026-11-17.

- Ansible: `ansible/raspberry/site.yml`; ролі `logging`, `wifi`, `common`, `docker_apps`, `thermal_cam`, `pi_dashboard`, `beszel_agent`, `outage_notify`, `space_cowboy`.
- Docker: `community.docker.docker_container`; Syncthing, Speedtest, Glances та інші застосунки залежать від defaults + host overrides. Digest-піни й оновлення через Renovate описані в `docs/deployment.md`. Music Assistant вимкнений у Pi 5 попри коментар про його розташування.
- NetworkManager/nmcli, fallback AP `10.42.0.1/24`, секрет `WIFI_CONFIG`; boot grace 3 хв, timer щохвилини, retry клієнтських мереж кожні 5 хв за відсутності AP-клієнтів. Роль не мігрує dhcpcd автоматично; зберігає netplan-generated профілі.
- Tailscale: віддалений SSH, доступ CI, вебінтерфейси. Hermes bind loopback + Tailscale Serve. Browser-to-host і container-to-host — різні мережеві шляхи.
- Pi Zero dashboard: роль `thermal_cam`, Python, `python3-spidev`, SQLite WAL, systemd services/timers. BME280 reader не потребує Blinka/venv/pip.
- `ping-reboot`: спільний cron кожні 5 хв на всіх Pi. За доступного інтернету перевіряє локальний стан Tailscale, а за наявності `thermal-web` перевіряє його HTTP. Події в `journalctl -t ping-reboot`, деталі в `docs/outage-notify.md`.
- SQLite локально, щоденна синхронізація Supabase через stdlib/PostgREST; cursor після успішного batch, повторюваний upsert. Актуальна схема — в коді/документації.
- Telegram: сповіщення; окрема personal Telegram інтеграція Hermes. Прямий API тест не доводить роботу через Hermes.
- Backup: Docker archives у Syncthing, за defaults 3 копії, перевірка строку щодня й після boot; для консистентних баз defaults зупиняють контейнери. Враховуй перерву сервісів.
- Logging defaults: journald 100 MiB / 7 днів; rsyslog daily / 7 compressed archives / threshold 10 MiB; Docker 3 × 10 MiB.
- CI: Python tests за шляхами, Windows Ansible lint, security checks; formatting/secrets через pre-commit.ci. Автодеплой лише змін `ansible/raspberry/**` на `main`; решта хостів вручну. Зміна скіла не запускає Pi deployment.
