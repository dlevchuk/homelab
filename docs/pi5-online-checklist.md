# Pi 5 після ввімкнення

Стан на 30 листопада 2026 року. Pi 5 відповідає через LAN. SSH через адресу
Tailscale з робочого Mac не відповів, хоча сам вузол відповідає на Tailscale ping.

## Доступ

- [x] Перевірити доступ і стан Docker. Для розгортання використано `pi5.local`
  та збережений ключ хоста через `HostKeyAlias`.

  ```bash
  ssh -i ~/.ssh/raspberry -o BatchMode=yes -o ConnectTimeout=7 \
    -o HostKeyAlias=pi5.tail72e9f.ts.net \
    pi@pi5.local 'hostname; systemctl is-active tailscaled docker; docker ps'
  ```

## MQTT для Home Assistant

- [x] Перевірити host network Home Assistant та доступність порту `1883`.
- [x] Додати й розгорнути Mosquitto через Ansible лише на Pi 5. Брокер
  слухає `127.0.0.1:1883` з `allow_anonymous true`. Порт недоступний через
  LAN і Tailscale. MQTT publish/subscribe із контейнера Home Assistant пройшов.
- [x] Додати MQTT-інтеграцію в Home Assistant через **Settings → Devices & services**.
  Home Assistant підтвердив підключення до `127.0.0.1:1883` без логіна й пароля.

## Digest-піни та Watchtower

- [x] Звірити вісім digest із запущеними зовнішніми образами, зафіксувати їх у
  групових змінних Pi 5 і зупинити Watchtower з політикою `restart=no`.
  Решта контейнерів працює. `pi5-dashboard` зібрано з Dockerfile окремо.
- [ ] Конфігурація Renovate вже є в `main`. Підтвердити доступ GitHub App до `dlevchuk/homelab` і перевірити перший PR із digest-оновленнями. Automerge має залишатися вимкненим.

## Резервна копія секретів

- [x] Зберегти сім керованих мереж Pi 5 та fallback AP у зашифрованому Vault
  під ключем `vault_wifi_config_by_host.rpi-pi5`. Перевірено розшифрування.

## Дашборд Pi 5

- [x] Розгорнути `pi5_dashboard` і перевірити головну сторінку, `/sensors`,
  статичні ресурси, відповідь API датчиків, стан host helper і healthcheck контейнера.
