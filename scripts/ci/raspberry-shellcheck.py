"""Lint shell scripts and render Ansible shell templates with fixture values."""
from pathlib import Path
import shlex
import subprocess
import tempfile

from jinja2 import Environment, StrictUndefined

ROOT = Path(__file__).resolve().parents[2]
SOURCES = (ROOT / "scripts", ROOT / "ansible/raspberry")
FIXTURES = {
    "inventory_hostname": "example-pi",
    "docker_dir": "/home/pi/docker",
    "docker_backup_dest": "/home/pi/backup",
    "docker_backup_keep": 3,
    "docker_backup_due_days": 6,
    "docker_backup_stop_containers": True,
    "docker_backup_excludes": ["syncthing/sync"],
    "docker_uid": 1000,
    "docker_gid": 1000,
    "wifi_interface": "wlan0",
    "wifi_ap_conn_name": "example-hotspot",
    "wifi_ap_ssid": "Example AP",
    "wifi_ap_password": "test password",  # pragma: allowlist secret
    "wifi_ap_ip": "10.42.0.1/24",
    "wishlist_sync_dir": "/home/pi/wishlist",
    "wishlist_branch": "main",
}


def main():
    jinja = Environment(undefined=StrictUndefined, trim_blocks=True, keep_trailing_newline=True)
    jinja.filters.update(quote=shlex.quote, bool=bool)
    scripts = sorted(path for source in SOURCES for path in source.rglob("*.sh"))
    templates = sorted(path for source in SOURCES for path in source.rglob("*.sh.j2"))
    failed = subprocess.run(["shellcheck", *scripts], check=False).returncode != 0
    with tempfile.TemporaryDirectory() as directory:
        for index, template in enumerate(templates):
            rendered = Path(directory) / f"{index}-{template.stem.removesuffix('.sh')}.sh"
            print(f"Checking {template.relative_to(ROOT)}", flush=True)
            rendered.write_text(jinja.from_string(template.read_text()).render(FIXTURES))
            failed |= subprocess.run(["shellcheck", rendered], check=False).returncode != 0
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
