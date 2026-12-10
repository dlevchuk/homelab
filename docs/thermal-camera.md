# Raspberry Pi telemetry dashboards

[← Documentation](index.md) · [Source files](../ansible/raspberry/roles/thermal_cam/)

The `thermal_cam` Ansible role deploys the Pi Zero dashboard for outage schedules and host telemetry, with a Raspberry Pi favicon marked **0** to distinguish it from Pi 5’s **5** favicon. Pi Zero uses a BMP280 over SPI0 for live temperature and pressure and their historical charts.

The dashboard serves HTML, CSS and JavaScript from `thermal-static/`.
Settings updates, reboot, and shutdown require POST with an
`application/json` object. Power requests use `{}`.
The role installs the BME, SQLite, outage and media Python modules alongside the
entry point. Pi Zero's former buzzer endpoint has been removed.

On Pi Zero, click **Settings** to open a dialog over the current tab to edit the location coordinates, outage address or URL, service start date and optional birth date. **Infographics** uses the available page width and stacks its cards on narrow screens. On wide screens **Military** and **Birthday** sit side by side as equal-height cards. The **Military** card groups the counters from 19 February 2014, 24 February 2022 and the configured service start date. **My Service** also shows service days as a percentage of the days since 24 February 2022. The separate **Birthday** section shows age, elapsed days and days until the next birthday using the configured birth date and Kyiv calendar dates. For 29 February birthdays, the countdown uses 28 February in non-leap years. The **Travel** panel shows visited countries and territories, coverage of seven regions, and expandable regional lists. **Europe** starts collapsed. The denominators are the 249 entries available in the picker. Grouping follows [UN M49](https://unstats.un.org/unsd/methodology/m49/overview/), with the Americas split into North and South America and the existing Taiwan code grouped in Asia. The panel’s **Edit List** button opens the same dialog at the country search. In **Settings**, search by Ukrainian or English name, add or remove countries, then save. The monthly calendar is on the **Power Outages** tab below **Hours Without Power**. On wide screens, **Overview** aligns the Raspberry Pi Pinout and Host System cards side by side, with the environmental charts in a full-width row below. On narrow screens, the cards stack. By default the pinout collapses to rows with connected pins and includes a **Show all 40 pins** toggle, along with a Pi Zero 2 W component-side orientation diagram showing odd pins (1–39) toward the board center and even pins (2–40) toward the board edge. The host card includes CPU, RAM and disk gauges, CPU temperature, throttling status and CPU, RAM and CPU temperature charts for the last hour. Pi Zero samples these metrics every minute and stores them in SQLite, so history is available when the page opens. In **Host System**, expand **Pi Zero Boot History** to see the current boot and the latest retained journal entries. Previous durations cover the logged intervals.

## Camera archive

The previous camera implementation, systemd configuration and documentation are preserved in [Git revision `374243e`](https://github.com/dlevchuk/homelab/tree/374243e7af8def7a24152977115028f62ac05dd7/ansible/raspberry/roles/thermal_cam). There are no camera recordings or snapshots to archive. The telemetry service uses `/home/pi/thermal_recordings/` for its database and settings.

## BMP280 on Raspberry Pi Zero

Power off both boards and the breadboard supply before moving the sensor. Connect the BMP280 directly to Pi Zero using SPI0/CE0.

| Module pin | Pi Zero physical pin | Function |
| --- | ---: | --- |
| `VCC` | 1 | 3.3 V |
| `GND` | 9 | Ground |
| `SCL` | 23 | GPIO11 / SPI0 SCLK |
| `SDA` | 19 | GPIO10 / SPI0 MOSI |
| `SDO` | 21 | GPIO9 / SPI0 MISO |
| `CSB` | 24 | GPIO8 / SPI0 CE0 |

After reconnecting the sensor, set `thermal_bme_enabled: true` in `group_vars/raspberry_zero.yml` and deploy the role. The role sets `dtparam=spi=on` and reboots Pi Zero when the boot setting changes. With the sensor disabled, it sets `dtparam=spi=off`. Failed sensor initialization closes the SPI descriptor before the next retry. The installed BMP280 responds with chip ID `0x58` and supplies temperature and pressure. The driver also accepts BME280 (`0x60`). Existing humidity history remains available for ranges that contain it. Open the Pi Zero dashboard at `http://<zero-host>:8080/` to see the readings and charts, or check `/health` for `bme280.available`. The database at `/home/pi/thermal_recordings/thermal.db` stores BME280 and outage history. The systemd timer syncs both with Supabase when credentials are configured.

The reader rejects skipped ADC measurements and flags temperature and pressure
that stay identical at the raw register level for 15 minutes. On a read
failure, the dashboard closes the SPI connection, then reopens it and resets
only the sensor on the next poll. Invalid samples are skipped in SQLite.

## Pi Zero in Home Assistant

The **Pi Zero** tab in the **Pi5 Tuzhar** dashboard shows BMP280 temperature and pressure,
a 24-hour chart, CPU temperature and uptime. Home Assistant on Pi 5 polls
Pi Zero over Tailscale every minute and builds its own history. The Pi Zero
dashboard continues to show its existing SQLite history. Deploy the Home
Assistant package on Pi 5 with the `ha_homelab` Ansible tag.

## Goodreads and IMDb

In **Infographics → Books & Films**, select **Refresh now** in either card header to check the backup repository and update both cards without uploading files. The selected card shows progress and the result, and both controls are disabled during the shared check. The button waits for the existing `thermal-media-sync.service` and then shows whether any data changed. Legacy CSV/ZIP API uploads are still supported. The dashboard distinguishes the last successful repository check from the last successful export per provider. Export timestamps are read from the optional metadata-only `backup-status` branch; an unreported source stays unknown until its next backup with the updated extension.

Pi Zero checks the private `dlevchuk/web-account-backup` repository every Monday at 03:00 Kyiv time via `thermal-media-sync.timer`. Each card shows the next scheduled check in Kyiv time below its **Imported** timestamp. The check imports only changed CSVs after the browser extension writes them to GitHub. The timer uses a read-only repository deploy key. After replacing Pi Zero, register its new public key from `/home/pi/.ssh/id_thermal_media.pub` in the backup repository. Check the timer with `systemctl list-timers thermal-media-sync.timer` and the last import with `journalctl -u thermal-media-sync.service -n 20`.

The reading chart uses Goodreads **Date Read** from the read shelf. The film chart uses IMDb **Date Rated** for movies and TV movies. Ratings for TV series and mini-series are counted separately. The database stores aggregates and up to three recent titles per provider.

## HTTP Endpoints

| Endpoint | Method | Description |
| :--- | :--- | :--- |
| `/` | `GET` | HTML dashboard interface |
| `/health` | `GET` | BME280, host and GPIO status |
| `/settings` | `GET` | Current dashboard settings |
| `/settings/update` | `POST` | Save settings from a JSON object |
| `/outage` | `GET` | Current outage schedule and availability |
| `/api/db/bme280?hours=N` | `GET` | Stored BME280 readings and aggregates (24 hours by default) |
| `/api/db/outage?days=N` | `GET` | Daily outage statistics from SQLite for last N days (default 30) |
| `/api/db/outage_calendar`, `/api/db/outage_monthly` | `GET` | Calendar and monthly outage totals |
| `/api/media` | `GET` | Imported book and film summaries and the next scheduled import |
| `/api/media/refresh` | `POST` | Start the GitHub backup sync and return both updated summaries; same-origin, empty body, `Content-Type: application/json` |
| `/api/media/books`, `/api/media/films` | `POST` | Import a CSV or ZIP with `Content-Type: application/octet-stream` |
| `/sys/reboot`, `/sys/shutdown` | `POST` | Restart or power off Pi Zero |

---

## Configuration (Environment Variables)

| Variable | Default | Description |
| :--- | :--- | :--- |
| `THERMAL_PORT` | `8080` | HTTP server port |
| `THERMAL_REC_DIR` | `~/thermal_recordings` | Directory for the database and dashboard settings |
| `THERMAL_DB_PATH` | `~/thermal_recordings/thermal.db` | Path to SQLite database (also used by `supabase_sync.py`) |
| `BME_DB_INTERVAL` | `300` | Interval in seconds between BME280 DB writes (minimum 60) |
| `SCRAPER_API_KEY` | `""` | ScraperAPI key, proxy for the outage schedule fetch (optional) |
| `ZENROWS_API_KEY` | `""` | ZenRows key, fallback proxy for the outage schedule fetch (optional) |

Set `thermal_chernihiv_outage_group` in Ansible to read the selected subgroup from the [public Chernihivoblenergo JSON](power-alerts.md) when the dashboard location is in the Chernihiv region. Set it to the subgroup for the dashboard's address and update it when the address changes. Opening the dashboard refreshes this schedule when the cache is at least 15 minutes old by default. The refresh button fetches it immediately. If a refresh fails, the dashboard keeps the last successful schedule for the current Kyiv date.

For locations without a configured JSON subgroup, the dashboard tries the direct request first and uses optional proxies when it fails. `thermal-web.service` loads the subgroup and proxy keys from `/home/pi/.thermal-web.env` (see [Secrets handling](#secrets-handling)).

The outage chart shows daily totals for the last 7 or 30 Kyiv calendar days, including today. The 3-month view shows monthly totals for the current month and the two preceding calendar months. The best-period card shows the day or month with the lowest recorded outage total for the selected view. Partial months are marked. Days without records are omitted.

Variables used only by `supabase_sync.py` (provided via `/home/pi/.supabase.env`, see below):

| Variable | Description |
| :--- | :--- |
| `SUPABASE_URL` | Project URL, e.g. `https://xxxx.supabase.co` |
| `SUPABASE_KEY` | `service_role` key (bypasses RLS, keep secret) |

---

## Running Manually

```bash
python3 thermal_web.py
```

Or with custom settings:

```bash
THERMAL_PORT=8080 python3 thermal_web.py
```

Run from the role's `files/` directory in a checkout, or use the installed
`/home/pi/thermal_web.py` on Pi Zero. Ansible deploys the Python modules, page
assets, and shared pinout files together.

---

## Systemd Service (`thermal-web.service`)

The script is managed via systemd at `/etc/systemd/system/thermal-web.service` (deployed by Ansible, source: `files/thermal-web.service`).

### Service Commands:

```bash
# Enable and start service
sudo systemctl enable --now thermal-web.service

# Check status
sudo systemctl status thermal-web.service

# Restart service
sudo systemctl restart thermal-web.service

# View live logs
sudo journalctl -u thermal-web.service -f
```

---

## Supabase Sync

On Pi Zero, a oneshot systemd unit pushes BME280 and outage data from the local SQLite DB (`thermal.db`) to Supabase daily (23:55 + up to 2 min random delay). `thermal_web.py` is not touched: SQLite runs in WAL mode, so the sync can read it concurrently.

### Components

| File | Purpose |
| :--- | :--- |
| `files/supabase_sync.py` | Incremental, idempotent sync (PostgREST upsert, stdlib only) |
| `files/thermal-sync.service` | `Type=oneshot` unit, loads `/home/pi/.supabase.env` |
| `files/thermal-sync.timer` | Daily trigger, `Persistent=true` (catches up after a missed run / power outage) |

### How it works

- **`bme280_readings`**: incremental by `ts`. Last synced timestamp is stored in the local SQLite table `sync_state` (`name='bme280_last_ts'`). Sent in batches of 500, with a safety cap of 20 000 rows per run. The cursor advances only after a successful batch, so a Supabase outage never loses data: the next run catches up.
- **`outage_daily`**: the last 3 days are re-sent every run (today's row can change during the day). Upsert on `(date, location)`.
- Upserts (`resolution=merge-duplicates`) make re-runs safe, no duplicates.
- First run uploads the whole history, later runs only new rows.

### Free tier budget

| Table | Rate | Estimate |
| :--- | :--- | :--- |
| `bme280_readings` | 1 row / 5 min = ~288 rows/day | ~10-15 MB/year |
| `outage_daily` | 1 row / day | negligible |

The free tier limit is 500 MB of database, so there is a large margin. The daily request also keeps the project from being paused for inactivity (free projects pause after 7 days without activity).

### SQL (run once in Supabase → SQL Editor)

```sql
-- BME280 readings (mirror of local SQLite table, ts = unix seconds)
create table if not exists bme280_readings (
  ts          bigint primary key,
  temperature real,
  humidity    real,
  pressure    real
);

-- Daily outage summary (mirror of local SQLite table)
create table if not exists outage_daily (
  date           text   not null,   -- YYYY-MM-DD
  location       text   not null,
  outage_minutes int    not null,
  power_minutes  int    not null,
  periods_count  int    not null,
  fetched_ts     bigint not null,
  primary key (date, location)
);

-- RLS enabled with NO policies: anon/authenticated have no access,
-- service_role bypasses RLS (used by supabase_sync.py)
alter table bme280_readings enable row level security;
alter table outage_daily    enable row level security;
```

Useful queries:

```sql
-- Row counts and latest data
select count(*) as rows, to_timestamp(max(ts)) as last_reading from bme280_readings;
select * from outage_daily order by date desc limit 7;

-- Daily averages
select date_trunc('day', to_timestamp(ts)) as day,
       round(avg(temperature)::numeric, 1) as temp,
       round(avg(humidity)::numeric, 1)    as hum,
       round(avg(pressure)::numeric, 1)    as pres
from bme280_readings
group by 1
order by 1 desc;

-- Table sizes (to watch the 500 MB free tier limit)
select pg_size_pretty(pg_total_relation_size('bme280_readings')) as bme280,
       pg_size_pretty(pg_total_relation_size('outage_daily'))    as outage,
       pg_size_pretty(pg_database_size(current_database()))      as database;
```

Optional retention (only if the DB ever gets close to the limit):

```sql
delete from bme280_readings where ts < extract(epoch from now() - interval '12 months');
```

### Local SQLite schema (for reference)

Created by `thermal_web.py` (`ThermalDB`):

```sql
CREATE TABLE bme280_readings (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts INTEGER NOT NULL, temperature REAL, humidity REAL, pressure REAL
);
CREATE INDEX idx_bme_ts ON bme280_readings(ts);

CREATE TABLE outage_daily (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  date TEXT NOT NULL, location TEXT NOT NULL,
  outage_minutes INTEGER NOT NULL, power_minutes INTEGER NOT NULL,
  periods_count INTEGER NOT NULL, fetched_ts INTEGER NOT NULL,
  UNIQUE(date, location)
);
```

Created by `supabase_sync.py`:

```sql
CREATE TABLE IF NOT EXISTS sync_state (name TEXT PRIMARY KEY, value INTEGER NOT NULL);
```

### Secrets handling

The `thermal_cam` role writes env files with mode `0600`, owner `pi`, and
`no_log`. CI supplies values from GitHub Secrets. Local runs can supply the
same settings through [Ansible Vault](deployment.md#recover-a-deployment-without-github-secrets):

| File | Content | Used by |
| :--- | :--- | :--- |
| `/home/pi/.supabase.env` | `SUPABASE_URL`, `SUPABASE_KEY` | `thermal-sync.service` |
| `/home/pi/.thermal-web.env` | `SCRAPER_API_KEY`, `ZENROWS_API_KEY` | `thermal-web.service` |

`.supabase.env` is written only when both Supabase secrets are non-empty. `.thermal-web.env` is always written (empty values are fine, the proxies are optional). A change of `.thermal-web.env` restarts `thermal-web`.

Key rotation: update the GitHub secret → run the `Run Ansible Playbook` workflow via `workflow_dispatch` (limit `rpi-zero`).

### Operations

```bash
# Run the sync right now and see the result
sudo systemctl start thermal-sync.service
journalctl -u thermal-sync.service -n 20

# Next scheduled run
systemctl list-timers thermal-sync.timer

# Force a full re-sync (safe, upsert): reset the cursor
sqlite3 ~/thermal_recordings/thermal.db "DELETE FROM sync_state WHERE name='bme280_last_ts';"
```

---

## Deployment (Ansible via GitHub Actions)

The role `ansible/raspberry/roles/thermal_cam` runs as a standalone service on the `raspberry_zero` group by `ansible/raspberry/site.yml`. The `Run Ansible Playbook` workflow (`.github/workflows/ansible.yml`) runs it over Tailscale on every push to `main` that touches `ansible/raspberry/**`, or manually.

What the role does:

- installs packages and adds the Pi Zero user to `spi,gpio`
- copies `thermal_web.py` and `supabase_sync.py` to `/home/pi/`
- writes `/home/pi/.thermal-web.env` and `/home/pi/.supabase.env` (600)
- installs `thermal-web.service`, `thermal-sync.service`, `thermal-sync.timer` into `/etc/systemd/system/`
- enables and starts `thermal-web.service` and `thermal-sync.timer`
- restarts `thermal-web` only if the script, unit or env file changed

### Manual run

From GitHub: Actions → `Run Ansible Playbook` → Run workflow → `limit: rpi-zero`.

Locally:

```bash
ansible-playbook ansible/raspberry/site.yml -i ansible/raspberry/hosts --limit rpi-zero --tags thermal_cam
```

Supply the application variables through Vault or export `SUPABASE_URL`,
`SUPABASE_KEY`, `SCRAPER_API_KEY` and `ZENROWS_API_KEY` in the environment.

### Required GitHub Secrets:

- `THERMAL_REMOTE_HOST`: Hostname or Tailscale IP (e.g. `zero.tail72e9f.ts.net`)
- `THERMAL_REMOTE_PORT`: SSH port (default: `22`)
- `REMOTE_USER`: SSH username (e.g. `pi`)
- `SSH_PRIVATE_KEY`: Private SSH key for host authentication
- `TS_OAUTH_CLIENT_ID` / `TS_OAUTH_SECRET`: Tailscale OAuth credentials used by `tailscale/github-action` (tag `tag:ci`)
- `SUPABASE_URL`: Supabase project URL
- `SUPABASE_KEY`:
