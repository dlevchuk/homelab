# Deployment and CI

[← Repository overview](../README.md)

## Workflows

CI runs once per pull-request update, with conditional Python tests, Raspberry Pi
and Windows lint, and GitHub Actions security checks. New commits cancel outdated CI runs. The weekly CI
schedule runs only the security audit; a manual CI run executes all checks. File formatting
and secret detection remain in pre-commit.ci rather than being duplicated in Actions.
The stable `CI checks` job can be used as a required check, including for documentation-only PRs.
When migrating branch protection, replace the old `lint` / `zizmor` required checks with
`CI checks`; keep the pre-commit.ci check if already required.

Deployment runs on changes to `ansible/raspberry/**` on `main`, or manually. Power alerts
keep their daily GitHub schedule. Both send Telegram failure notifications within their
own jobs, without starting a separate notification workflow. Deployment is not interrupted
by newer runs. Retired workflows were removed; their history remains in Git.

## Ansible

Only `ansible/raspberry/**` is deployed by CI (`ansible.yml`, triggered on pushes that touch `ansible/raspberry/**`). Other hosts are run manually:

```bash
ansible-playbook -i ansible/linux_laptop/hosts ansible/linux_laptop/site.yml
ansible-playbook -i ansible/wsl/hosts ansible/wsl/site.yml
# windows: run from its own directory (ansible.cfg), see docs/windows.md
cd ansible/windows && ansible-playbook site.yml
```

For pushes to `main`, CI scopes dashboard-only changes to the affected hosts
and roles:

| Changed path under `ansible/raspberry/` | Host | Tag |
| --- | --- | --- |
| `roles/pi_dashboard/**` | `rpi-pi4,rpi-pi5` | `pi_dashboard` |
| `roles/thermal_cam/**` | `rpi-zero` | `thermal_cam` |

Changes to more than one listed component combine their hosts and tags. Shared
changes, including Homepage templates used by both dashboards, trigger a full
deployment. CI also uses a full deployment when it cannot establish the push
diff or the previous commit has no successful push deployment. A scoped
deployment fails if a selected host is offline, so a later push can fall back
to the full playbook.

Pull requests changing the Raspberry Pi playbook or its deployment scripts
run a syntax check, the basic ansible-lint profile, ShellCheck, and yamllint.
Shell templates are rendered with fixture values before ShellCheck runs.
The lint check allows the role variable names used by the existing inventory.
The deploy workflow uses a generated inventory under the runner's temporary
directory and checks SSH host keys collected over Tailscale during setup.

### Docker image updates

Pi 4 and Pi 5 application image digests were checked against the running
containers. Watchtower is retired. Full Raspberry Pi deployments remove its
old container if present and retain its volumes. Review image updates through
Renovate pull requests.
Mosquitto on Pi 5 is pinned to an ARM64-compatible image.

[Renovate configuration](../.github/renovate.json) is on `main`. It tracks
Docker images in Raspberry Pi Ansible YAML and Dockerfiles, with automerge
disabled. In the [Renovate GitHub App](https://github.com/apps/renovate),
select only `dlevchuk/homelab` and verify that the first Renovate pull request
matches the intended images. Review ARM architecture support and release notes
before merging. Dependabot continues to handle GitHub Actions dependencies.

Manual run of a single Pi from GitHub: Actions → `Run Ansible Playbook` → Run workflow → `limit` (`rpi-pi4`, `rpi-zero`, `rpi-pi5`). Tick `check` for a dry-run (`--check --diff`, nothing is changed on the hosts). Shell/command tasks are skipped in check mode, so treat the result as a preview, not a guarantee.

Pi 4 runs Trixie arm64. Its existing FAT boot partition is mounted at
`/boot/firmware`, and the kernel is managed by `linux-image-rpi-v8`.

## Deployment

Deployment is configured via `tailscale/github-action`, giving CI access to the Tailscale network. Requires:

- **OAuth Credentials**: `TS_OAUTH_CLIENT_ID` and `TS_OAUTH_SECRET` (tag `tag:ci`)

GitHub Actions supplies application secrets through the environment. A local
deployment can load encrypted Ansible Vault variables instead. The roles write
application env files with mode `0600`.

### Recover a deployment without GitHub Secrets

The local recovery vault includes application variables recovered from Pi Zero
and Pi 4, and managed Wi-Fi profiles for Pi 4 and Pi 5. GitHub-only credentials, including
Tailscale OAuth for CI, require recovery from their original source. To create
a replacement vault, use `ansible-vault create /path/to/raspberry.vault.yml`.
The playbook accepts the following encrypted variables.

| Credential | Ansible variables |
| --- | --- |
| Telegram token | `outage_notify_bot_token`, `docker_backup_bot_token`, `changedetection_telegram_token` |
| Telegram destination | `outage_notify_chat_id`, `docker_backup_chat_id`, `changedetection_telegram_chat_id` |
| Supabase | `thermal_supabase_url`, `thermal_supabase_key` |
| Outage proxies | `thermal_scraper_api_key`, `thermal_zenrows_api_key` |
| Wi-Fi config | `vault_wifi_config_by_host` (mapping from inventory host to its Wi-Fi config), or `wifi_config_raw` for a shared JSON string or mapping |
| Application credentials | `changedetection_api_key`, `portainer_admin_password`, `beszel_agent_key` |

```bash
ansible-playbook -i ansible/raspberry/hosts ansible/raspberry/site.yml \
  --limit rpi-zero --check --ask-vault-pass \
  -e @/path/to/raspberry.vault.yml \
  -e "ansible_ssh_private_key_file=$HOME/.ssh/raspberry"
```

Keep a copy of the repo and encrypted file outside GitHub, and store the vault
password separately in a password manager. Keep a separate recovery copy of
the deployment SSH key and a way to obtain Tailscale access. To bring GitHub CI
back, recreate its Tailscale OAuth credentials and restore the workflow secrets
from their sources or the vault. Verify the vault password and a local dry run
before relying on the backup.

For the local macOS vault, replace `--ask-vault-pass` with
`--vault-password-file scripts/raspberry-vault-password.sh`. The helper reads
the `homelab-raspberry-ansible-vault` item from the current user's Keychain.
If Keychain is unavailable, the same password can be entered at the Vault prompt.

### Required GitHub Secrets

- **Tailscale**: `TS_OAUTH_CLIENT_ID`, `TS_OAUTH_SECRET` (tag `tag:ci`)
- **SSH & Fleet**: `SSH_PRIVATE_KEY`, `REMOTE_USER`, `REMOTE_HOST`, `REMOTE_PORT`, `THERMAL_REMOTE_HOST`, `THERMAL_REMOTE_PORT`, `PI5_REMOTE_HOST`, `PI5_REMOTE_PORT`
- **Wi-Fi Configuration**: `WIFI_CONFIG` (JSON with client networks and the hotspot password, format in [Wi-Fi Configuration](wifi.md))
- **Notifications & Cloud**: `TELEGRAM_TOKEN`, `TELEGRAM_TO`, `SUPABASE_URL`, `SUPABASE_KEY`, `SCRAPER_API_KEY`, `ZENROWS_API_KEY`
- **Wishlist monitoring**: `CHANGEDETECTION_API_KEY` for Changedetection integration.

## Disabling Docker applications

Setting a Docker application’s `enable_*` flag to `false` removes its role-managed container on the next deployment; bind-mounted data and volumes are retained. Unmanaged containers are left alone. The Beszel agent retains its existing rule: it is enabled when either `enable_beszel_agent` or `enable_beszel` is true.

## Local checks

```bash
python3 -m unittest discover -s tests -v
ansible-playbook -i ansible/raspberry/hosts ansible/raspberry/site.yml --syntax-check
ansible-lint --profile basic --skip-list 'var-naming[no-role-prefix]' ansible/raspberry/site.yml
python3 scripts/ci/raspberry-shellcheck.py
yamllint -d '{extends: relaxed, rules: {line-length: disable, document-start: disable, truthy: disable}}' ansible/raspberry .github/workflows
pre-commit run --all-files
```

## Log retention

The `logging` role applies to all Raspberry Pis, including Pi Zero: system journals
use a 100 MiB target and seven-day retention; rsyslog text logs rotate daily with
seven compressed archives and a 10 MiB threshold. Ansible-managed Docker containers
use three 10 MiB log files each. The first full deployment may recreate containers
to apply these limits. See [policy, overrides and verification](logging.md).

The `pi_dashboard` role deploys the Docker dashboard and its local host helper on Pi 4 and Pi 5. History is stored in `/var/lib/<instance>-host/monitoring.sqlite3`. See the [dashboard guide](pi-dashboard.md) for configuration, Homepage handover, and recovery.

## MeTube on Pi 4

Open MeTube over Tailscale at `http://raspberrypi.tail72e9f.ts.net:8081`
or from the Pi 4 Dashboard. MeTube binds to the Pi 4 Tailscale IPv4 address
and relies on tailnet access controls.

Downloads and queue state persist in `/home/pi/docker/metube/downloads`.
This directory is under the Docker backup root, so large downloads can
increase archive size. To deploy MeTube and refresh its dashboard card, limit
the Raspberry Pi playbook to `rpi-pi4` and use `--tags metube,pi_dashboard`.
