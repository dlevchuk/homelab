# Pi Dashboard quick start

Use Docker with the Compose plugin on a 64-bit Raspberry Pi OS or Linux system.
The published image supports Linux ARM64 and AMD64.

1. Extract this ZIP and open its directory.
2. Run `docker compose up -d`.
3. Open <http://localhost:8080/> on the Pi. The initial configuration shows a Raspberry Pi website card.
4. Replace the example card with your services in `dashboard.json`. Use `examples.json` for the three patterns below. Then run `docker compose up -d --force-recreate`.

The included `.env` selects the published image version. Update `DASHBOARD_PORT` in that file if port 8080 is taken. For access from another device, set `DASHBOARD_BIND` to your Pi's LAN or Tailscale IPv4 address and open that address with the configured port. The default bind is loopback.

## Which address should a card use?

`url` is what your **browser** opens. The HTTP check runs **inside the dashboard container**. Set `siteMonitor` when the container needs a different URL. Set it to `false` to skip the check.

| Where the service runs | Browser URL | Check from inside Docker |
| --- | --- | --- |
| On the same Pi, published to its LAN | `http://192.168.1.20:8123/` | Use the same LAN address. Inside the dashboard container, `localhost` points to the dashboard itself. |
| In a shared Docker network | `http://192.168.1.20:8096/` | Use `siteMonitor: "http://jellyfin:8096/"` after connecting the dashboard to Jellyfin's network. |
| On another LAN device | `http://192.168.1.30:5000/` | The same URL works if the dashboard container can reach the device. For a remote device use an address reachable from both the browser and container. |

The addresses and names in this table and in `examples.json` are placeholders. Replace them with your own. A service bound only to the Pi's loopback needs a container-reachable endpoint before it can be checked in bridge networking.

### Join an existing Docker network

Set `DASHBOARD_SERVICE_NETWORK` in `.env` to the actual network name shown by `docker network ls`. The target container must already belong to that network. Start with both Compose files:

```sh
docker compose -f compose.yaml -f compose.network.yaml up -d
```

Keep both `-f` arguments for restarts and configuration changes. The browser still uses the published URL, while the health check can use the Docker service name.

## Scope

This setup gives you service cards, bookmarks and HTTP status. For Docker discovery and Linux host metrics, add the optional override:

```sh
docker compose -f compose.yaml -f compose.metrics.yaml up -d
```

Both containers use the same versioned image. The second process exposes a restricted Docker read API over a shared Unix socket. It needs access to a rootful Docker Engine socket. The dashboard reads CPU, RAM, uptime and load from mounted host files. Disk usage refers to the filesystem containing `dashboard.json` unless you set `DASHBOARD_DISK_PATH` to a file or directory on another local filesystem. Metrics and incidents share the persistent SQLite volume. Keep the metrics override when restarting the project.

Board controls require the hardware integration configured separately with Ansible. The included JSON Schema describes the basic options used by this starter. The repository guide covers the additional options supported by newer releases.
