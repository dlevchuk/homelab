#!/usr/bin/env python3
"""Import new Goodreads and IMDb CSV snapshots from the read-only backup repository."""
import json
from pathlib import Path
import subprocess
import tempfile

from thermal_web import MEDIA_MAX_BYTES, summarize_media_export, thermal_db

REPOSITORY = "git@github.com:dlevchuk/web-account-backup.git"
BRANCH = "main"
EXPORTS = {
    "books": "backups/goodreads/csv/library.csv",
    "films": "backups/imdb/csv/ratings.csv",
}
STATE = Path("/var/lib/thermal-media-sync/checkpoint.json")


def git(*args, cwd=None):
    return subprocess.check_output(["git", *args], cwd=cwd, timeout=90)


def main():
    try:
        state = json.loads(STATE.read_text())
    except FileNotFoundError:
        state = {}
    head = git("ls-remote", "--exit-code", REPOSITORY, f"refs/heads/{BRANCH}").split()[0].decode()
    if state.get("head") == head:
        print("Backup repository unchanged.", flush=True)
        return

    with tempfile.TemporaryDirectory() as checkout:
        git("clone", "--quiet", "--depth=1", "--filter=blob:none", "--no-checkout",
            "--branch", BRANCH, REPOSITORY, checkout)
        head = git("rev-parse", "HEAD", cwd=checkout).decode().strip()
        for kind, path in EXPORTS.items():
            entry = git("ls-tree", "HEAD", "--", path, cwd=checkout).split()
            if not entry:
                print(f"{kind}: export missing, keeping the current summary.", flush=True)
                continue
            blob = entry[2].decode()
            if state.get(kind) == blob:
                continue
            if int(git("cat-file", "-s", blob, cwd=checkout)) > MEDIA_MAX_BYTES:
                raise ValueError(f"{kind}: export exceeds the import size limit")
            summary = summarize_media_export(kind, git("cat-file", "blob", blob, cwd=checkout))
            updated = thermal_db.save_media_summary(kind, summary)
            state[kind] = blob
            print(f"{kind}: {'imported' if updated else 'already current'} ({summary['count']} entries).", flush=True)

    state["head"] = head
    temporary = STATE.with_suffix(".tmp")
    temporary.write_text(json.dumps(state))
    temporary.replace(STATE)


if __name__ == "__main__":
    main()
