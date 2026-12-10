#!/usr/bin/env python3
"""Import new Goodreads and IMDb CSV snapshots from the read-only backup repository."""
import json
from pathlib import Path
import subprocess
import tempfile
import time

from thermal_web import MEDIA_FRESHNESS_PATH, MEDIA_MAX_BYTES, summarize_media_export, thermal_db

REPOSITORY = "git@github.com:dlevchuk/web-account-backup.git"
BRANCH = "main"
EXPORTS = {
    "books": "backups/goodreads/csv/library.csv",
    "films": "backups/imdb/csv/ratings.csv",
}
STATE = Path("/var/lib/thermal-media-sync/checkpoint.json")


def git(*args, cwd=None):
    return subprocess.check_output(["git", *args], cwd=cwd, timeout=90)


def sync_exports():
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

def sync_freshness():
    """Read timestamp-only metadata from the independent backup-status branch."""
    branch = "backup-status"
    rows = git("ls-remote", REPOSITORY, f"refs/heads/{branch}").split()
    sources = {}
    now = int(time.time())
    if rows:
        with tempfile.TemporaryDirectory() as checkout:
            git("clone", "--quiet", "--depth=1", "--single-branch", "--branch", branch, REPOSITORY, checkout)
            for site in ("imdb", "goodreads", "feedly"):
                path = "freshness/" + site + ".json"
                if not git("ls-tree", "HEAD", "--", path, cwd=checkout):
                    continue
                if int(git("cat-file", "-s", "HEAD:" + path, cwd=checkout)) > 4096:
                    raise ValueError("Backup freshness metadata is too large.")
                row = json.loads(git("show", "HEAD:" + path, cwd=checkout))
                if not isinstance(row, dict):
                    raise ValueError("Invalid backup freshness metadata.")
                stamp = row.get("capturedAt")
                if (type(row.get("schema")) is not int or row["schema"] != 1 or row.get("site") != site
                        or type(stamp) is not int or not 0 < stamp <= (now + 300) * 1000):
                    raise ValueError("Invalid backup freshness metadata.")
                sources[site] = stamp // 1000
    temporary = MEDIA_FRESHNESS_PATH.with_suffix(".tmp")
    temporary.write_text(json.dumps({"checked": now, "sources": sources}))
    temporary.replace(MEDIA_FRESHNESS_PATH)


def main():
    sync_exports()
    sync_freshness()


if __name__ == "__main__":
    main()
