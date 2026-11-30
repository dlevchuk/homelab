# Pi 5 після ввімкнення

Стан на 30 листопада 2026 року. Pi 5 вимкнений. Завдання нижче можна виконати незалежно одне від одного після відновлення доступу.

## Доступ

- [ ] Перевірити SSH через Tailscale і стан Docker.

  ```bash
  ssh -i ~/.ssh/raspberry -o BatchMode=yes -o ConnectTimeout=7 \
    pi@pi5.tail72e9f.ts.net 'hostname; systemctl is-active tailscaled docker; docker ps'
  ```

## MQTT для Home Assistant

- [ ] Перевірити, що контейнер Home Assistant використовує host network і порт `1883` вільний.
- [ ] Додати Mosquitto в Ansible, увімкнути його лише на Pi 5. Перевірений ARM64-образ — `eclipse-mosquitto:2.1.4-alpine@sha256:fa12172a051310efe5bcb7a6a11b77bd5faacb82cbacd7742aa758bf024fd8e4`.
- [ ] Розгорнути брокер із `allow_anonymous true`. Обмежити доступ адресою `127.0.0.1:1883` на Pi 5.
- [ ] Додати MQTT-інтеграцію в Home Assistant із брокером `127.0.0.1:1883` і порожніми полями логіна та пароля. Перевірити публікацію й отримання тестового повідомлення, а також відсутність MQTT-порту на LAN і Tailscale.

## Digest-піни та Watchtower

- [ ] Зняти `RepoDigests` за ID образів, які реально використовують запущені контейнери Pi 5. Локально зібраний `pi5-dashboard` звірити окремо з його Dockerfile.
- [ ] Додати й перевірити digest-піни Pi 5 в Ansible. Після звірки зупинити Watchtower та вимкнути його автозапуск на Pi 5. Підтвердити, що решта контейнерів працює.
- [ ] Конфігурація Renovate вже є в `main`. Підтвердити доступ GitHub App до `dlevchuk/homelab` і перевірити перший PR із digest-оновленнями. Automerge має залишатися вимкненим.

## Резервна копія секретів

- [ ] Додати відновлені керовані профілі Wi‑Fi Pi 5 до наявного зашифрованого Ansible Vault під ключем `vault_wifi_config_by_host.rpi-pi5`. Зберегти записи інших хостів і перевірити розшифрування без виводу значень. Пароль Vault зберігається в macOS Keychain.

## Дашборд Pi 5

- [ ] Розгорнути локальні зміни `pi5_dashboard` окремим тегом Ansible. Перевірити головну сторінку, `/sensors`, статичні ресурси, стан host helper і читання датчиків.
