"""Load the same dashboard settings in the web app and host helper."""
import json
from pathlib import Path
from urllib.parse import urlsplit


def read_config(path):
    config = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(config, dict):
        raise ValueError("dashboard.json must contain an object")
    for key in ("title", "favicon"):
        if key in config and not isinstance(config[key], str):
            raise ValueError(f"{key} must be a string")
    if not isinstance(config.get("sensors", False), bool):
        raise ValueError("sensors must be a boolean")
    docker = config.get("docker", {})
    if not isinstance(docker, dict) or not isinstance(docker.get("discover", True), bool):
        raise ValueError("docker.discover must be a boolean")
    hidden = docker.get("hiddenContainers", [])
    if not isinstance(hidden, list) or not all(isinstance(name, str) for name in hidden):
        raise ValueError("docker.hiddenContainers must be a list of strings")
    services = read_groups(config.get("services", {}))
    bookmarks = read_groups(config.get("bookmarks", {}), bookmarks=True)
    return config, services, bookmarks


def read_groups(groups, *, bookmarks=False):
    if not isinstance(groups, dict):
        raise ValueError("services and bookmarks must be objects keyed by group name")
    normalized = []
    for group, cards in groups.items():
        if not isinstance(cards, list):
            raise ValueError(f"{group} must contain a list of cards")
        entries = []
        for card in cards:
            if not isinstance(card, dict) or not isinstance(card.get("name"), str) or not card["name"].strip():
                raise ValueError(f"Every card in {group} needs a non-empty name")
            entry = {key: value for key, value in card.items() if key not in ("name", "url")}
            if "url" in card:
                entry["href"] = http_url(card["url"])
            elif bookmarks:
                raise ValueError(f"Bookmark {card['name']} needs a url")
            if "siteMonitor" in entry and entry["siteMonitor"] is not False:
                http_url(entry["siteMonitor"])
            entries.append({card["name"]: [entry] if bookmarks else entry})
        normalized.append({group: entries})
    return normalized


def http_url(value):
    if not isinstance(value, str):
        raise ValueError("Expected an HTTP(S) URL")
    parsed = urlsplit(value)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Expected an absolute HTTP(S) URL")
    return value
