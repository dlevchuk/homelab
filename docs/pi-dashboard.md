# Raspberry Pi Dashboard

[← Documentation](index.md)

The `pi_dashboard` Ansible role deploys the same service dashboard on Pi 4 and Pi 5.

| Host | Dashboard | Container | Sensors & Pins |
| --- | --- | --- | --- |
| Pi 4 | `http://<pi4-host>:3005/` | `pi-dashboard` | Off |
| Pi 5 | `http://<pi5-host>:8080/` | `pi5-dashboard` | On |
| Pi Zero | [Telemetry and outages](thermal-camera.md) | `thermal-web.service` | Managed by `thermal_cam` |

## Services and bookmarks

Service cards open their web interfaces in a new tab and show local container state, CPU, memory and cumulative RX/TX where available. Bookmarks open in a new tab. Set `"pinned": true` on a bookmark to show it above the collapsible groups. The first group starts expanded. Unlisted containers can be discovered automatically. Service cards share the same dimensions at a given viewport width. Linked cards show Docker state and HTTP availability in stacked badges in the upper-right corner. Hover over a truncated badge for the full status. The HTTP badge reports latency or the reason for failure, including DNS, timeout, TLS, connection, invalid response or unexpected status. By default, redirects and HTTP 401 and 403 count as reachable. The availability summary and incident journal show outages and their duration. Container and host metrics refresh every 15 seconds, with timestamps when data becomes stale.

The default **Bookmarks** catalog on both Pis includes **External Services**
(hosted management, notifications, registries and CI) and **External Data Sources**
(outage, weather, geocoding and optional scraping providers). These are browser
links, not availability checks; they use public sign-in, project or provider
pages, never service API keys, webhooks or Healthchecks ping URLs.

Host Status shows uptime, load, CPU, RAM and root disk usage, plus one hour of CPU, RAM and CPU temperature history. The managed host helper also shows active and since-boot throttling conditions. Unsupported readings are shown as unavailable. The container retains 24 hours of host samples and 30 days of service history in SQLite and keeps current outages until recovery. Tap an HTTP badge to open check details. The 24-hour outage log remains available. **Availability history** shows 7- and 30-day windows, the share of recorded checks that were available, incident counts and duration, hours sampled, and hourly mean response latency. Hours without samples are visible as gaps. Older probe samples cannot be reconstructed. **Host Status** shows availability, the outage journal and host metrics together. The database survives container replacement. On Pi 5, Portainer, Dozzle and Beszel link to the Pi 4 hubs while displaying metrics from the local agents.

## Configuration

Set these values in inventory group or host variables and apply the `pi_dashboard` tag. Each instance operates on the host where it is deployed.

| Variable | Purpose |
| --- | --- |
| `enable_pi_dashboard` | Deploy the dashboard and its local helper. |
| `pi_dashboard_instance` | Instance name for Docker, systemd, and storage directories. Keep it stable to retain the same history. |
| `pi_dashboard_title`, `pi_dashboard_favicon` | Page title and favicon stem. The repository supplies numbered Pi 4 and Pi 5 favicons and a generic Raspberry Pi logo. |
| `pi_dashboard_state_dir` | Host directory mounted at `/app/state` for the container database. |
| `pi_dashboard_bind`, `pi_dashboard_port` | Host IPv4 address and HTTP port. The default bind is `0.0.0.0`. The dashboard relies on network access controls. |
| `pi_dashboard_network_mode` | Docker networking mode. Pi 4 uses `bridge`. Pi 5 uses `host` to reach the Tailscale HTTPS endpoint for Hermes. In host mode the app listens directly on the configured host address and port. |
| `pi_dashboard_sensors` | Show **Sensors & Pins** and serve `/sensors`. The current wiring view is designed for the Pi 5 hardware profile. |
| `pi_dashboard_pi5_hardware` | Enable the RP1, SPI, fan, and LED MQTT integration for the wired Pi 5. Leave disabled on services-only hosts. The Pi 5 hardware API remains available to Home Assistant when only the tab is hidden. |
| `pi_dashboard_discover_containers`, `pi_dashboard_hidden_containers` | Enable discovery and omit selected unlisted Docker container names. |
| `pi_dashboard_services`, `pi_dashboard_bookmarks` | Override the generated catalogs with grouped lists of cards or bookmarks. Defaults use the role’s catalog templates and service flags. |

Ansible writes one `dashboard.json` to `/opt/<instance>/config/` and mounts that directory read-only in Docker. The web app and host helper read the same file. The container performs HTTP checks and records history. The helper supplies live host and Docker data and optional hardware controls. Edit inventory variables on managed hosts and reapply the role. The JSON controls the content, and the role still controls listening addresses, hardware permissions and the local socket.

```json
{
  "title": "Raspberry Pi 4",
  "favicon": "favicon-pi4",
  "sensors": false,
  "docker": {
    "discover": true,
    "hiddenContainers": ["pi-dashboard"]
  },
  "services": {
    "Tools": [
      {
        "name": "Portainer",
        "url": "http://pi4.example:9000",
        "description": "Docker management",
        "icon": "portainer",
        "container": "portainer"
      }
    ]
  },
  "bookmarks": {
    "Documentation": [
      {"name": "Ansible", "url": "https://docs.ansible.com/"}
    ]
  }
}
```

Group and card order follow the file. The [JSON Schema](../ansible/raspberry/roles/pi_dashboard/files/dashboard.schema.json) is bundled with the example for editor suggestions. Run `python3 dashboard_config.py dashboard.json` from the standalone bundle to validate a file and see the exact group, card and invalid field.

A service can set `siteMonitor` to a URL, `false` to skip the check, or a settings object:

```json
"siteMonitor": {
  "url": "https://service.example/health",
  "expectedStatuses": [200, 204],
  "timeoutSeconds": 5,
  "failureThreshold": 3
}
```

Each field is optional. The URL defaults to the card URL. A missing `expectedStatuses` keeps the default policy (2xx, 3xx, 401 and 403). Timeout defaults to 3 seconds (range 0.1–30). The failure threshold defaults to 1 (range 1–10). Failed checks below the threshold appear as retrying. Once confirmed, the outage starts at the first consecutive failure and ends after a successful check. Use a PNG filename stem for `icon`. The icon folder includes a Docker fallback. Service links and bookmarks use absolute HTTP(S) URLs.

## Standalone Docker

For the prebuilt image, download `pi-dashboard-starter-<version>.zip` from the GitHub Release, extract it, and run `docker compose up -d`. The included `.env` selects the version and port. The starter has a ready `dashboard.json`, its schema, and three examples that show how to use browser URLs and container-specific HTTP check URLs. Use the optional `compose.network.yaml` to join an existing Docker network.

Copy the role's `files/` directory as the Docker build context, or share the portable ZIP. The bundle includes the Dockerfile, Compose file, application, example JSON, favicons and static assets. Start with `cp dashboard.example.json dashboard.json` followed by `docker compose up -d --build`. The default published address is `127.0.0.1:8080`. See the [standalone instructions](../ansible/raspberry/roles/pi_dashboard/files/README.md) for port overrides and configuration reload.

Standalone Docker checks HTTP availability as well as serving the catalog and bookmarks. Its checks run inside the container, so use a reachable hostname or a container network address for the probe. Add `-f compose.history.yaml` after the base Compose file to enable persistent outage history. For a source build, use `docker compose -f compose.yaml -f compose.history.yaml up -d --build`. For the released image, use `compose.release.yaml` as the base file and set `DASHBOARD_IMAGE`. The override mounts the writable `dashboard-state` volume at `/app/state`. It retains ongoing incidents and 30 days of completed incidents and hourly aggregates across restarts. Without the volume, the standalone mode keeps current availability in memory. The Ansible profile always mounts the database directory and also stores CPU and RAM history. The host helper provides Docker metrics, discovery, and optional hardware controls.

### Optional Docker and host metrics

With the starter ZIP, run `docker compose -f compose.yaml -f compose.metrics.yaml up -d`.
The same image runs the dashboard and a socket proxy whose only routes list containers and read one-shot stats.
The proxy has no network access and mounts the rootful Docker Engine socket. The dashboard mounts only the proxy socket and the host files needed for CPU, RAM, load and uptime. Disk usage refers to the filesystem containing the mounted `dashboard.json` by default. Set `DASHBOARD_DISK_PATH` to a file or directory on the desired filesystem to override it.
The metrics override also persists samples and incidents to the dashboard SQLite volume. The existing Ansible profile can use its host helper for hardware integration.

### Diagnostics and custom icons

The **Diagnostics** dialog in the dashboard header shows whether configuration loaded, SQLite is writable, Docker is connected, and how the latest HTTP probes responded. For startup errors, inspect the container logs. For custom icons, mount a read-only PNG directory to `/etc/dashboard/icons` or use the bundled `compose.icons.yaml` override. On managed hosts, place the PNGs in the `icons/` subdirectory of the mounted dashboard configuration directory and restart the dashboard. Set `icon` to the filename stem.

### Image releases

The `Dashboard image` workflow builds and smoke-tests Linux AMD64 and ARM64 on pull requests that change the portable application. In GitHub Actions, open **Dashboard image**, select **Run workflow** on `main`, and enter a new version such as `v1.0.1`. The CLI equivalent is:

```sh
gh workflow run dashboard-image.yml --ref main -f version=v1.0.1
```

Before building, the workflow validates the version, source branch, and any existing release tag. After both builds pass, the workflow creates `dashboard-v1.0.1`, publishes a multi-platform tag in GHCR, and checks that the public manifest includes AMD64 and ARM64. It starts the published image by digest with the starter Compose file and checks the health and service endpoints. The GitHub Release includes that digest, a changelog from the preceding dashboard tag, the starter and source ZIPs, and their SHA-256 checksums. Pushing a `dashboard-vMAJOR.MINOR.PATCH` tag at a commit merged to `main` also starts the release. A rerun reuses a tag at the same commit and preserves an existing release. Repository About metadata and GHCR package visibility are managed in GitHub settings.

Recipients of a published image need only `compose.release.yaml` and `dashboard.json`. Set `DASHBOARD_IMAGE` to the published tag. The source-based Compose build remains available.

## Runtime and data

The dashboard runs in Docker as the host user's UID/GID, with a read-only filesystem, no added capabilities, and no Docker socket mount. The host helper supplies telemetry over a local Unix socket. GPIO, SPI and the OLED I²C bus are mapped only for the Pi 5 hardware profile. The dashboard image is built with BuildKit on the Pi. An uncached build requires access to its package and image registries.

| Runtime | Path or name |
| --- | --- |
| Image and build sources | `local/<instance>:latest`, `/opt/<instance>/` |
| Host helper unit | `<instance>-host.service` |
| Socket | `/run/<instance>-host/api.sock` |
| History | `/var/lib/<instance>/state/monitoring.sqlite3`, mounted at `/app/state/monitoring.sqlite3` |

Both dashboard URLs keep their existing network exposure. The Pi 5 keeps its existing instance name, hardware API paths, and MQTT bridge. The Docker health check uses `/api/health` to confirm the host helper is reachable.

## Hardware


| Device | Signal | Physical pin |
| --- | --- | --- |
| WS2813 LEDs | SPI0 MOSI (BCM GPIO10) | 19 |
| MH-FMD buzzer | BCM GPIO24 | 18 |
| HC-SR505 PIR | BCM GPIO25 | 22 |
| SC1148 cooler | Blue PWM (BCM GPIO18) / yellow tach (BCM GPIO23) | 12 / 16 |
| SSD1306 OLED | I²C-1 SDA (GPIO2) / SCL (GPIO3) | 3 / 5 |
| Breadboard common ground | GND | 20 |

The red SC1148 wire goes to the breadboard +5 V rail. The black wire goes to the shared GND rail. The YwRobot 545043 powers the breadboard's +5 V rail, including the cooler. GPIO18 carries the PWM signal, not the cooler's power supply. The RTC battery uses the separate `J5 / BAT` connector. The GPIO pinout labels physical pins 2 and 4 as 5 V; the breadboard has its own power supply.

The 128 × 64 SSD1306 OLED responds at `0x3C`. Connect VCC and GND to the
MB-102 3.3 V and shared ground rails. Connect SDA and SCL to physical pins 3
and 5 on Pi 5. The hardware role enables I²C at boot and loads `i2c-dev`.
In **Device Controls**, **Show system status** displays CPU temperature, CPU
load and RAM usage. It refreshes with the host metrics. **Pixel dance** loops a
monochrome animation, **Scroll text** continuously scrolls custom text from the
**Scrolling text** input, and **Clear display** blanks the screen. Selecting
another mode stops the loop.

Ansible loads `pwm-fan` and the `pi5-fan-gpio18` correction for RP1 PWM0 channel 2 and the falling-edge tachometer on GPIO23, two pulses per revolution. Kernel overlays and boot configuration remain on the host and are not managed inside Docker.

Fan thresholds are 45 / 55 / 65 / 72 °C with 5 °C hysteresis. Each overlay parameter is on a separate short `dtparam` line: a previous long line was truncated by firmware. See the [Raspberry Pi config.txt limit](https://www.raspberrypi.com/documentation/computers/config_txt.html). Current live thresholds were also corrected through sysfs without reboot. Other overlay changes still require reboot.

“Auto” immediately selects the temperature-appropriate cooling state. Maximum/off are temporary state commands; the kernel's `step_wise` policy remains active. Fan status uses tachometer and PWM; the dashboard does not measure the +5 V supply voltage.

## Interface and hardware errors

The dashboard handles HTTP requests concurrently and gives idle connections
five seconds to send data. If the UI stalls, compare local requests to `/sensors`
and `/api/status` with the Docker health status before restarting the container.

The hardware page shares the services page palette and card styling. In the pinout legend, muted copper indicates 5 V, ochre indicates 3.3 V, and green indicates GPIO. “Wiring & GPIO” combines the header and breadboard, highlights related modules/pins, and optionally shows all 40 pins. The pinout includes a Pi 5 component-side orientation diagram and column guide showing odd pins (1–39) toward the board center and even pins (2–40) toward the board edge. Supply/wiring details are collapsible. GPIO states use readable names; physical pin numbers and BCM GPIO remain separate.

Connection status reflects successful API polling. The initial loading label is shown only before the first response; normal background polling keeps “Connected” visible without blinking. Errors/timeouts dim stale readings. PIR, GPIO, SPI and tachometer errors are separate; unavailable PIR is not shown as “no motion,” and missing tachometer is distinct from zero RPM. Failed GPIO/SPI initialization requires restarting the container after correcting the underlying device/permission problem.

The hardware dashboard shows live PIR state, last motion and an in-memory session counter. Use Home Assistant for recorded motion history.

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

On the first deployment with container-owned history, the role updates the helper to telemetry-only and imports a SQLite backup of the former host database. It retains the original under `/var/lib/<instance>-host/` as a migration backup and imports only when the destination database is absent. Back up the current SQLite database using SQLite’s backup API. Keep one dashboard container per state directory. Monitoring history has a gap while the container is stopped because only the container records it.

```sh
ansible-playbook -i ansible/raspberry/hosts ansible/raspberry/site.yml \
  --limit rpi-pi4,rpi-pi5 --tags pi_dashboard
```

To preview a revision on another port, use `--limit rpi-pi4 --extra-vars pi_dashboard_port=3006` with the dashboard tag. This updates the existing instance. To recover, deploy a known-good revision. See the [Pi 5 post-start checklist](pi5-online-checklist.md) for hardware and MQTT verification.

```sh
# Substitute pi5-dashboard on Pi 5.
docker logs --tail 100 pi-dashboard
systemctl status pi-dashboard-host
journalctl -u pi-dashboard-host -b
curl --unix-socket /run/pi-dashboard-host/api.sock http://localhost/status
```

The Pi 5 dashboard uses its Tailscale hostname for local service links and
HTTP checks, even when Ansible connects over the LAN. Cards for hubs hosted on
Pi 4 report reachability from Pi 5 over Tailscale.

## Pi 5 in Home Assistant

Open **Pi 5** in the Home Assistant sidebar. The responsive layout groups
host and fan readings, motion and hardware controls, planned outages from
the outage mirror, and a 12-hour history. On wider screens, sections sit side by side.
The WS2813-2 tile includes a brightness slider. The motion event counter
starts over when the Pi 5 dashboard process restarts.

Open **Pi5 Tuzhar** in the Home Assistant sidebar. The **Pi 5** view
contains the host controls and outage schedule. The **Tuzhar** view contains
the temperature, humidity and battery readings and the Zigbee gateway status.

The Pi 5 overview puts live host readings and motion controls first, then
planned outages and OLED controls. The 12-hour ApexCharts cards show CPU temperature and motion (clear or active)
below, side by side on wider screens. The **Pi Zero** tab under **Pi5 Tuzhar**
keeps the sensor view without an external shortcut; the separate **Pi Zero**
sidebar dashboard still links to its hardware dashboard.

The **SSD1306 OLED** section controls the physical Pi 5 display. **Outage
countdown** is the startup screen and uses Home Assistant's existing outage
schedule mirror. It counts down to the scheduled electricity outage, not to
the separate Pi shutdown. It always looks for the next start, including
tomorrow if published; it does not count down to power restoration. If
there is no known upcoming outage or the schedule is unavailable, it shows
that state instead of a misleading zero. Select
**Outage countdown** to return after using another display mode. **System
status** shows live CPU temperature, CPU load and RAM usage. **Pixel dance**
plays the animation, **OLED scrolling text** + **Scroll text** scrolls custom
text across the display, and **Clear display** blanks the screen.

**Beep** plays one short tone. **Motion alert** plays two short tones and
flashes the pair red for five seconds when the PIR records new motion.
The previous LED setting resumes after the alert. A manual LED command
overrides the flash. The Pi 5 dashboard's own alarm toggle uses the same
signal and takes over triggering it when enabled.

The **Fan output** tile shows the PWM percentage.

Open **Car** in the Home Assistant sidebar. Its compact **Diesel prices** card lists standard diesel (ДП) from the installed Ukraine Fuel Prices integration in ascending UAH/L order. Stale or unavailable prices and premium diesel (ДП+) are omitted from the current list. **Diesel price history** shows seven days of Recorder data in two ApexCharts cards. Prices stay flat until the next recorded change, and tapping a legend item hides or shows that network. Each chart scales to its own prices; compare the axis labels when switching charts. Each current price links to a Google Maps search for nearby stations in that network. The price list annotates standard Army+ Pluses diesel discounts published by the program. The annotations are maintained in YAML and displayed separately from the network price. Check current terms in the Army+ app.

**Before you drive** shows six-hour Open-Meteo forecasts near Home, using Home Assistant's Home zone rounded to 0.1° for the request. On wide screens the history charts sit side by side above the price and trip cards. **Documents and insurance** keeps the expiry and reminder settings. Set **Insurance expiry date** and enable **Insurance reminders** to get local Home Assistant notifications at 09:00 on the expiry date and 1, 7 and 14 days before.

The Home Assistant package polls the outage JSON mirror directly once a minute and Pi 5's local
dashboard every 15 seconds. When the outage schedule is stale or unreachable,
the reminder is suppressed. The reminder sends one Companion app notification
per scheduled slot, up to 15 minutes before it starts. If you replace the phone,
update the `notify.mobile_app_…` action in the package.

The `ha_homelab` Ansible tag deploys this package and its dashboard on Pi 5.
The role validates the Home Assistant configuration before restarting the
container. Ansible installs a checksum-pinned [ApexCharts Card](https://github.com/RomRider/apexcharts-card/releases/tag/v2.4.0)
module locally. HACS is not required, and existing Lovelace resources stay in their
current mode. Auto Entities adds **Needs attention** to Pi 5 (unavailable Pi Zero host sensors,
Zigbee gateway problems and battery percentages below 20); the card hides when there are no
matches. The disconnected Pi Zero environmental sensor is excluded. In **Car**, **Forecast details** opens a Bubble Card pop-up with an hourly road
forecast. Both are community cards, installed and checksum-pinned by Ansible like ApexCharts.
Do not add a second copy of these modules through Marketplace, HACS or Lovelace Resources.
The Pi Zero view and other dashboards keep their original cards.


### Pi 5 scheduled outage shutdown

Home Assistant rechecks the outage mirror directly during the minute five minutes before the reported start. If a forced refresh confirms the same start, it asks host systemd-logind for an orderly power-off over the existing local D-Bus mount. A failed refresh, changed start or missed window skips shutdown. Midnight starts are covered when the upstream JSON already includes tomorrow's schedule.

Disable **Pi 5 scheduled outage shutdown** under Home Assistant automations to pause it. If the scheduled outage is cancelled after the Pi has powered off, or its power supply stays on, wake it with the power button. Home Assistant runs on Pi 5 and is offline while it is off.


### Optional Ukrainian data sources

The Car dashboard shows current conditions from the [Ukrainian Hydrometeorological Center integration](https://github.com/denysdovhan/ha-ukr-hmc). Add a weather location for forecast-based conditions or a weather station for measured conditions. The card displays the available temperature and dew point (°C), humidity (%), pressure (hPa), and wind speed, gusts (m/s) and direction. It omits missing readings and does not change the Home Assistant unit preferences.

[Ukraine Energy Monitor](https://github.com/fastiuk/ukraine-energy-monitor) can be configured for the same provider and outage group as Pi Zero. The **Schedule cross-check** card on the Pi 5 dashboard compares the configured group 5.1 with the JSON mirror also used by Pi Zero. It shows whether the sources agree on the active outage or next start, and requires a successful Energy Monitor refresh in the last 15 minutes. Scheduled shutdown requires a fresh confirmation from the direct mirror. A fresh, published Energy Monitor schedule for the same day must also agree on the start time. An explicitly empty published schedule counts as disagreement. If Energy Monitor is stale, unreachable, or has no published schedule for that day, the direct mirror alone can confirm shutdown.
