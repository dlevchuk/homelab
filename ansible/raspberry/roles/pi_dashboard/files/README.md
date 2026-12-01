# Raspberry Pi Dashboard

A service and bookmark dashboard that runs in Docker on Linux without a Raspberry Pi or Ansible.

1. Keep the Dockerfile, Compose file, Python sources, JSON example, favicons, `static/`, and `service-icons/` together.
2. Copy the example to `dashboard.json` and edit it.
3. Build and start the container.

```sh
cp dashboard.example.json dashboard.json
docker compose up -d --build
```

Open <http://localhost:8080/>. To publish another local port, set `DASHBOARD_PORT=8081` when running Compose. Set `DASHBOARD_BIND` to a trusted interface address for remote access. Manage external access and authentication through your network or reverse proxy.

Run `python3 dashboard_config.py dashboard.json` to validate your file. The example points to the bundled JSON Schema for editor suggestions.

The JSON file controls the title, favicon, service groups, card order and bookmarks. Group names are customizable. Cards take a `name`, optional `url`, `description` and `icon`. Bookmarks require `name` and `url`. URLs must be absolute HTTP(S) addresses you can open in your browser. Use the icon's filename without `.png`. Unknown icons fall back to Docker.

After editing the file, use `docker compose up -d --force-recreate` to load it, including when your editor replaces the file atomically.

The standalone image also checks HTTP(S) availability and latency from inside the container. Use `siteMonitor` to override a card’s URL, set it to `false` to skip a check, or set an object with `url`, `expectedStatuses`, `timeoutSeconds` and `failureThreshold`. The dashboard shows the HTTP result separately from Docker state when host metrics are available. Standalone outage history is optional. Add `-f compose.history.yaml` after the base Compose file to keep 30 days of completed incidents and hourly probe aggregates, as well as ongoing incidents in a SQLite volume. Add `compose.metrics.yaml` to enable Docker discovery and Linux host metrics with the same image. For a source build use:

```sh
docker compose -f compose.yaml -f compose.metrics.yaml build dashboard
docker compose -f compose.yaml -f compose.metrics.yaml up -d
```

For a published image, use `compose.release.yaml` as the base and set `DASHBOARD_IMAGE`. The override enables the SQLite volume. The proxy runs from the same image, has no network and exposes only container list and one-shot stats over a shared Unix socket. The default Docker Engine socket is `/var/run/docker.sock`. Disk usage is measured on the filesystem containing `dashboard.json`; set `DASHBOARD_DISK_PATH` to a mounted-path source on another local filesystem if needed. Pi 5 hardware also requires the Pi 5 build profile and host device permissions, configured by the repository's Ansible role.

## Diagnostics and custom icons

Open the **Diagnostics** dialog from the dashboard header to check the loaded configuration, SQLite write access, Docker connectivity and the latest probes. If startup fails before the dashboard can serve the page, run `docker compose logs dashboard` for the configuration or database error.

Put PNGs in an `icons/` directory beside the Compose file, and set the card or pinned bookmark's `icon` to the filename without `.png`. Start with `docker compose -f compose.yaml -f compose.icons.yaml up -d`. Use `compose.release.yaml` as the base if that is the file used to deploy the released image. Keep the override in later Compose commands and recreate the dashboard when remounting or changing icons. Custom icons override built-in icons with the same name.

## Use a published image

With a released image, keep only `compose.release.yaml` and your `dashboard.json`:

```sh
DASHBOARD_IMAGE=ghcr.io/dlevchuk/pi-dashboard:v1.0.0 docker compose -f compose.release.yaml up -d
```

Replace the example version with a published tag. Registry authentication is needed if the package is private. The image tag selects the matching Linux platform on AMD64 and ARM64. For configuration changes, use the same image variable and add `--force-recreate`.
