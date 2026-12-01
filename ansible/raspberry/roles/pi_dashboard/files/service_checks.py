"""HTTP availability rules shared by standalone Docker and the host helper."""
import time
from http.client import HTTPConnection, HTTPSConnection, HTTPException
from urllib.parse import urlsplit


def check_service(target):
    href, url = target
    started = time.monotonic()
    status = None
    try:
        address = urlsplit(url)
        connection_type = HTTPSConnection if address.scheme == 'https' else HTTPConnection
        connection = connection_type(address.hostname, address.port, timeout=3)
        try:
            path = address.path or '/'
            if address.query:
                path += '?' + address.query
            connection.request('GET', path)
            status = connection.getresponse().status
        finally:
            connection.close()
    except (OSError, HTTPException, ValueError):
        pass
    return href, {
        'available': status is not None and (200 <= status < 400 or status in (401, 403)),
        'status': status,
        'latency_ms': round(1000 * (time.monotonic() - started)) if status is not None else None,
    }


def check_targets(groups, pool):
    targets = {}
    for group in groups:
        for entries in group.values():
            for entry in entries:
                for service in entry.values():
                    href = service.get("href")
                    if href and service.get("siteMonitor") is not False:
                        targets[href] = service.get("siteMonitor") or href
    return dict(pool.map(check_service, targets.items()))


def stamp_checks(results, started, updated_at):
    return {
        href: {
            **check,
            "updated_at": updated_at,
            "unavailable_since": None if check["available"] else (started.get(href) or updated_at),
        }
        for href, check in results.items()
    }
