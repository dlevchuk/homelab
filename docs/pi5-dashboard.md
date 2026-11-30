# Raspberry Pi 5 sensor dashboard

The `pi5_dashboard` Ansible role runs the ARM64 Docker container `pi5-dashboard` at `http://<pi5-host>:8080/`, with hardware controls at `/sensors`. The separate `pi5-dashboard-host.service` supplies host telemetry and fixed fan commands through a local Unix socket. The former `pi5-dashboard.service`, standalone script and user sudo rule have been removed. Dashboard access and hardware controls still require no sign-in; network exposure is unchanged.

## Services and containers

The dashboard shows **Infrastructure** and **Applications** on the home page. On wide screens, the two service sections occupy separate vertical columns. The third column shows Pi 5 uptime, CPU utilization, 1/5/15-minute load averages, RAM use, root filesystem use, and bookmarks from the shared Homepage catalog. On narrow screens, host status appears first, then the service lists and bookmarks. The **Sensors & Pins** link opens the hardware dashboard at `/sensors`. Ansible builds the service catalog from the shared Homepage template. The whole linked card opens its service, and the name remains a keyboard-accessible link. Service cards use locally served logos from [Dashboard Icons](https://github.com/homarr-labs/dashboard-icons) and link to their web interfaces and show local container status when a container is configured. Portainer, Dozzle, and Beszel each use one card with a link to the Pi 4 hub and metrics from their local Pi 5 agent. Containers outside the catalog also get cards. Agent containers appear under Infrastructure and the rest under Applications. Cards refresh every 15 seconds and show CPU, memory, and cumulative received (RX) and sent (TX) traffic in four aligned cells for running containers on Pi 5. Services without local metrics show a dash. The host helper samples Docker usage in the background and returns the most recent sample with container status. The badge shows HTTP reachability and round-trip time measured from Pi 5 for linked cards, or the Docker container state for cards without a link. Login challenges and redirects count as reachable. A summary counts available endpoints and shows the duration since the first failed check. The exact time is in the tooltip and the expandable incident journal. If a metrics refresh fails, the page keeps the last values, dims them and shows their sample time. CPU, RAM, and root disk usage use percentage rings, with used and total capacity shown for RAM and disk. The host widget charts the last hour of CPU and RAM readings with time markers and peaks. The root helper retains up to 24 hours of samples and completed incidents in `/var/lib/pi5-dashboard-host/monitoring.sqlite3` and keeps ongoing incidents until recovery. Samples and incident start times survive service restarts. The navigation switches between services and hardware in the same document and supports direct links and browser history.

## Runtime and data

- The container serves the interface from `static/`. Ansible copies the shared pinout assets into the image build directory. GPIO, SPI and the PIR worker initialize when the dashboard process starts.

- Image: `local/pi5-dashboard:latest`, built on the Pi from `/opt/pi5-dashboard/Dockerfile` and the role's Python files. Debian Trixie supplies Python, libgpiod v2 and spidev. Ansible uses `docker build` with BuildKit, sharing the cache with manual builds; registry failures are retried three times. `--pull=false` avoids forcing a base-image refresh, but an uncached build still needs network access. The legacy Docker API builder is not used.
- Non-root: host user's UID/GID, supplementary gpio/spi device groups, no added capabilities, no-new-privileges, read-only root filesystem, small `/tmp` tmpfs. No privileged mode, host root, Docker socket or writable `/sys` mount. In Ansible, keep the tmpfs specification as one quoted list item (`"/tmp:rw,noexec,nosuid,size=16m"`); an unquoted YAML flow list splits it at commas and Docker rejects `noexec` as a mount path.
- Devices: the RP1 gpiochip and `/dev/spidev0.0` for LEDs. Ansible discovers the chip by `pinctrl-rp1` label and resolves its real path; on the migrated Pi it is `/dev/gpiochip0`. Reapply the role if OS updates renumber GPIO devices.
- PIR history: `/home/pi/docker/pi5-dashboard/motion.sqlite3`, mounted at `/data/motion.sqlite3`. This is the active history database. The native database was removed only after verifying that all its records existed in this database.
- Timezone: `TZ=Europe/Kyiv` inside the container, matching the host’s Kyiv time.
- Restart: Docker `unless-stopped`; HTTP healthcheck checks access to host telemetry. Logs: JSON rotation, 3 × 10 MiB.
- Host helper: sources in `/opt/pi5-dashboard-host`, socket `/run/pi5-dashboard-host/api.sock` with root:pi ownership and mode 0660. The runtime directory is preserved during service restarts so the container's bind mount remains valid. No TCP listener.

The helper accepts `GET /status`, `GET /containers`, `GET /resources`, `GET /checks` and `POST /fan` with only `auto`, `on`, or `off`. It reads real host temperature, uptime, throttling, GPIO modes, fan PWM and RPM. It runs the existing root-owned `/usr/local/sbin/pi5-fan-control`; container requests never supply a shell command. The kernel temperature policy remains independent of Docker.

```sh
docker ps --filter name=pi5-dashboard
docker logs --tail 100 pi5-dashboard
docker inspect pi5-dashboard --format '{{.State.Health.Status}}'
systemctl status pi5-dashboard-host
journalctl -u pi5-dashboard-host -b
curl --unix-socket /run/pi5-dashboard-host/api.sock http://localhost/status
```

## Hardware


| Device | Signal | Physical pin |
| --- | --- | --- |
| WS2813 LEDs | SPI0 MOSI (BCM GPIO10) | 19 |
| MH-FMD buzzer | BCM GPIO24 | 18 |
| HC-SR505 PIR | BCM GPIO25 | 22 |
| SC1148 cooler | Blue PWM (BCM GPIO18) / yellow tach (BCM GPIO23) | 12 / 16 |
| Breadboard common ground | GND | 20 |

The red SC1148 wire goes to the breadboard +5 V rail. The black wire goes to the shared GND rail. The YwRobot 545043 powers the breadboard's +5 V rail, including the cooler. GPIO18 carries the PWM signal, not the cooler's power supply. The RTC battery uses the separate `J5 / BAT` connector. The GPIO pinout labels physical pins 2 and 4 as 5 V; the breadboard has its own power supply.

Ansible loads `pwm-fan` and the `pi5-fan-gpio18` correction for RP1 PWM0 channel 2 and the falling-edge tachometer on GPIO23, two pulses per revolution. Kernel overlays and boot configuration remain on the host and are not managed inside Docker.

Fan thresholds are 45 / 55 / 65 / 72 °C with 5 °C hysteresis. Each overlay parameter is on a separate short `dtparam` line: a previous long line was truncated by firmware. See the [Raspberry Pi config.txt limit](https://www.raspberrypi.com/documentation/computers/config_txt.html). Current live thresholds were also corrected through sysfs without reboot. Other overlay changes still require reboot.

“Auto” immediately selects the temperature-appropriate cooling state. Maximum/off are temporary state commands; the kernel's `step_wise` policy remains active. Fan status uses tachometer and PWM; the dashboard does not measure the +5 V supply voltage.

## Interface and hardware errors

The dashboard handles HTTP requests concurrently and gives idle connections
five seconds to send data. If the UI stalls, compare local requests to `/sensors`
and `/api/status` with the Docker health status before restarting the container.

The hardware page shares the services page palette and card styling. In the pinout legend, muted copper indicates 5 V, ochre indicates 3.3 V, and green indicates GPIO. “Wiring & GPIO” combines the header and breadboard, highlights related modules/pins, and optionally shows all 40 pins. Supply/wiring details are collapsible. GPIO states use readable names; physical pin numbers and BCM GPIO remain separate.

Connection status reflects successful API polling. The initial loading label is shown only before the first response; normal background polling keeps “Connected” visible without blinking. Errors/timeouts dim stale readings. PIR, GPIO, SPI and tachometer errors are separate; unavailable PIR is not shown as “no motion,” and missing tachometer is distinct from zero RPM. Failed GPIO/SPI initialization requires restarting the container after correcting the underlying device/permission problem.

The PIR history panel starts collapsed. PIR records rising edges in SQLite, retaining up to 1000 events. The page offers “Last hour” and “Today,” counts retained events and shows 5-minute/hourly bars plus the latest 20 events. Day boundaries follow the Pi's timezone. The counter “This session” resets with the process; stored history survives container restart/recreation. History predates Docker when migrated from the original database.

LED modes change only after successful SPI transfer. Transfer failure returns HTTP 503; background effect failure also makes the UI state unconfirmed. WS2813 has no feedback channel: successful SPI transfer does not prove physical illumination. Brightness 0–100% scales output RGB without changing the selected source color and applies to rainbow. Brightness defaults to 100% after restart. Off retains the last source RGB; startup and graceful shutdown send an off frame.

### WS2813 in Home Assistant

When local Mosquitto and Home Assistant's MQTT integration are running, the
`pi5-led-mqtt.service` bridge discovers **WS2813-2** as one RGB light. Its
controls support on/off, color, brightness, and **Solid** or **Rainbow**.
The bridge uses Mosquitto on `127.0.0.1:1883`. The dashboard remains the
SPI owner. It reports the current light state to Home Assistant, including
changes made from the Pi dashboard, within about two seconds. A dashboard or
SPI error marks the light unavailable.

Check the bridge with `journalctl -u pi5-led-mqtt -b` and check its source
state at `http://127.0.0.1:8080/api/leds/state` from the Pi.

## Deploy and recovery

See the [Pi 5 post-start checklist](pi5-online-checklist.md) for pending
deployment checks, MQTT for Home Assistant, digest pins and Wi-Fi backup.

Reapply the `pi5_dashboard` Ansible role on `rpi-pi5`. It installs the helper, builds the image, discovers device/group IDs and starts the container. On a host that still has the old service, the role stops it before acquiring hardware in Docker, migrates its database only if the destination does not exist, and removes the retired files after the API is ready. The old database is removed only after record verification. On Pi reboot, helper and Docker start automatically; brief startup ordering differences recover on subsequent API polls.

The native fallback and its sudo permissions are retired. Recover the application by rebuilding a known-good repository revision with Ansible, keeping `/home/pi/docker/pi5-dashboard` intact. Restarting/recreating the container must not delete that directory. Keep the host helper and `/usr/local/sbin/pi5-fan-control`: the container requires them for telemetry and fan commands.

Before replacing or restoring history, stop the container and make a consistent SQLite backup. For example, on the Pi:

```sh
docker stop pi5-dashboard
python3 - <<'PYTHON'
from contextlib import closing
import sqlite3
from pathlib import Path
source = Path.home() / 'docker/pi5-dashboard/motion.sqlite3'
target = source.with_name('motion.backup.sqlite3')
with closing(sqlite3.connect(source)) as src, closing(sqlite3.connect(target)) as dst:
    src.backup(dst)
PYTHON
docker start pi5-dashboard
```

## Pi 5 in Home Assistant

Open **Pi 5** in the Home Assistant sidebar. The responsive layout groups
host and fan readings, motion and hardware controls, planned outages from
Pi Zero, and a 12-hour history. On wider screens, sections sit side by side.
The WS2813-2 tile includes a brightness slider. The motion event counter
starts over when the Pi 5 dashboard process restarts.

**Beep** plays one short tone. **Motion alert** plays two short tones and
flashes the pair red for five seconds when the PIR records new motion.
The previous LED setting resumes after the alert. A manual LED command
overrides the flash. The Pi 5 dashboard's own alarm toggle uses the same
signal and takes over triggering it when enabled.

The fan tachometer shows unavailable when the reported value is outside the
display range. Use **Open Pi 5 Dashboard** to open wiring, GPIO and fan controls.

The Home Assistant package polls Pi Zero once a minute and Pi 5's local
dashboard every 15 seconds. When the outage schedule is stale or unreachable,
the reminder is suppressed. The reminder sends one Companion app notification
per scheduled slot, up to 15 minutes before it starts. If you replace the phone,
update the `notify.mobile_app_…` action in the package.

The `ha_homelab` Ansible tag deploys this package and its dashboard on Pi 5.
The role validates the Home Assistant configuration before restarting the
container. Existing Home Assistant integrations and dashboards stay in their
own configuration.

## Post-migration cleanup

The cleanup removes the retired dashboard unit, its standalone script and development copies, the old fan-control sudo rule, temporary migration/build uploads and unused older dashboard images. The source database is checked against the active database before removal. Docker images used by any container and images belonging to other applications are retained; no global Docker prune is performed.

Keep these live paths:

| Path | Purpose |
| --- | --- |
| `/opt/pi5-dashboard` | Docker build source |
| `/opt/pi5-dashboard-host` | Host helper and telemetry source |
| `/run/pi5-dashboard-host` | Local helper socket |
| `/home/pi/docker/pi5-dashboard` | Persistent PIR history |
| `/etc/systemd/system/pi5-dashboard-host.service` | Host helper autostart |
| `/usr/local/sbin/pi5-fan-control` | Fixed fan commands used by the helper |

The old `pi5-dashboard.service` template and direct host/sudo fallback were also removed from the repository. The container now always uses the local helper socket.
