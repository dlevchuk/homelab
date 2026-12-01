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

The JSON file controls the title, favicon, service groups, card order and bookmarks. Group names are customizable. Cards take a `name`, optional `url`, `description` and `icon`. Bookmarks require `name` and `url`. URLs must be absolute HTTP(S) addresses you can open in your browser. Use the icon's filename without `.png`. Unknown icons fall back to Docker.

After editing the file, use `docker compose up -d --force-recreate` to load it, including when your editor replaces the file atomically.

The standalone image serves the catalog and bookmarks. A separately deployed host helper enables HTTP availability checks, Docker discovery and metrics, and host history. Pi 5 hardware also requires the Pi 5 build profile and host device permissions, configured by the repository's Ansible role.
