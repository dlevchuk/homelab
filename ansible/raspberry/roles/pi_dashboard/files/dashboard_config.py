"""Load and validate dashboard settings for the web app and host helper."""
import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit


def read_config(path):
    try:
        config = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError(f"{path}: {error}") from error
    if not isinstance(config, dict):
        raise ValueError("dashboard.json must contain an object")
    for key in ("title", "favicon"):
        if key in config and not isinstance(config[key], str):
            raise ValueError(f"{key}: expected a string")
    if not isinstance(config.get("sensors", False), bool):
        raise ValueError("sensors: expected a boolean")
    docker = config.get("docker", {})
    if not isinstance(docker, dict):
        raise ValueError("docker: expected an object")
    if not isinstance(docker.get("discover", True), bool):
        raise ValueError("docker.discover: expected a boolean")
    hidden = docker.get("hiddenContainers", [])
    if not isinstance(hidden, list) or not all(isinstance(name, str) for name in hidden):
        raise ValueError("docker.hiddenContainers: expected a list of strings")
    return config, read_groups(config.get("services", {})), read_groups(config.get("bookmarks", {}), bookmarks=True)


def read_groups(groups, *, bookmarks=False):
    key = "bookmarks" if bookmarks else "services"
    if not isinstance(groups, dict):
        raise ValueError(f"{key}: expected an object keyed by group name")
    normalized = []
    for group, cards in groups.items():
        group_path = f"{key}[{group!r}]"
        if not isinstance(cards, list):
            raise ValueError(f"{group_path}: expected a list of cards")
        entries = []
        for index, card in enumerate(cards):
            path = f"{group_path}[{index}]"
            if not isinstance(card, dict) or not isinstance(card.get("name"), str) or not card["name"].strip():
                raise ValueError(f"{path}.name: expected a non-empty name")
            path += f" ({card['name']})"
            entry = {key: value for key, value in card.items() if key not in ("name", "url", "href")}
            for field in ("description", "icon", "container"):
                if field in entry and not isinstance(entry[field], str):
                    raise ValueError(f"{path}.{field}: expected a string")
            if bookmarks and "pinned" in entry and type(entry["pinned"]) is not bool:
                raise ValueError(f"{path}.pinned: expected a boolean")
            if "url" in card:
                entry["href"] = http_url(card["url"], f"{path}.url")
            elif bookmarks:
                raise ValueError(f"{path}.url: required for bookmarks")
            if "siteMonitor" in entry:
                if "href" not in entry and entry["siteMonitor"] is not False:
                    raise ValueError(f"{path}.url: required for HTTP monitoring")
                validate_monitor(entry["siteMonitor"], f"{path}.siteMonitor")
            entries.append({card["name"]: [entry] if bookmarks else entry})
        normalized.append({group: entries})
    return normalized


def validate_monitor(value, path):
    if value is False:
        return
    if isinstance(value, str):
        http_url(value, path)
        return
    if not isinstance(value, dict):
        raise ValueError(f"{path}: expected false, an HTTP(S) URL, or a settings object")
    if unknown := value.keys() - {"url", "expectedStatuses", "timeoutSeconds", "failureThreshold"}:
        raise ValueError(f"{path}.{sorted(unknown)[0]}: unknown setting")
    if "url" in value:
        http_url(value["url"], f"{path}.url")
    if "expectedStatuses" in value:
        statuses = value["expectedStatuses"]
        if not isinstance(statuses, list) or not statuses or not all(type(code) is int and 100 <= code <= 599 for code in statuses):
            raise ValueError(f"{path}.expectedStatuses: expected a non-empty list of HTTP codes (100–599)")
    timeout = value.get("timeoutSeconds", 3)
    if type(timeout) not in (int, float) or not 0.1 <= timeout <= 30:
        raise ValueError(f"{path}.timeoutSeconds: expected a number from 0.1 to 30")
    threshold = value.get("failureThreshold", 1)
    if type(threshold) is not int or not 1 <= threshold <= 10:
        raise ValueError(f"{path}.failureThreshold: expected an integer from 1 to 10")


def http_url(value, path):
    if isinstance(value, str) and not any(char.isspace() for char in value):
        try:
            parsed = urlsplit(value)
            port = parsed.port
            if parsed.scheme in ("http", "https") and parsed.hostname and port != 0:
                return value
        except ValueError:
            pass
    raise ValueError(f"{path}: expected an absolute HTTP(S) URL with a valid port")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Validate a dashboard.json file")
    parser.add_argument("path")
    args = parser.parse_args()
    try:
        read_config(args.path)
    except ValueError as error:
        parser.exit(1, f"{error}\n")
    print(f"{args.path}: valid dashboard configuration")
