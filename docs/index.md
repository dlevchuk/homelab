# Documentation

[← Repository overview](../README.md)

## Infrastructure

- [Deployment and CI](deployment.md) — workflows, secrets, manual deployment and local checks.
- [Deployment credential recovery](deployment.md#recover-a-deployment-without-github-secrets) — Ansible Vault and macOS Keychain.
- [Docker image updates](deployment.md#docker-image-updates) — digest pins, Watchtower and Renovate review.
- [Wi-Fi](wifi.md) — networks and fallback hotspot.
- [Backup and restore](backup-restore.md) — Docker data and SD-card recovery.
- [Log retention](logging.md) — journald, rsyslog and Docker policies.
- [Windows](windows.md) — OpenSSH bootstrap, applications and upgrades.

## Services and monitoring

- [Pi Dashboard](pi5-dashboard.md) — service cards, host metrics, bookmarks, sensors and GPIO controls.
- [Pi 5 post-start checklist](pi5-online-checklist.md) — pending MQTT, image pins, Vault and dashboard work.
- [Hermes](hermes.md) — assistant and personal Telegram integration.
- [Wishlist monitoring](wishlist.md) — Changedetection.io and price synchronization.
- [Telemetry dashboards](thermal-camera.md) — outages, BME280 and host telemetry.
- [Power and internet recovery](outage-notify.md) — reboot events and durable notifications.
- [Power alerts](power-alerts.md) — text summaries from public Chernihivoblenergo JSON.
- [Meteo](meteo.md) — weather reports; workflow currently disabled.

## Archive

- [Retired integrations](deprecated/index.md) — status, historical guides and backups.
