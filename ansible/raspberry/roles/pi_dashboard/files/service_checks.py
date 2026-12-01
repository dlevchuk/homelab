"""HTTP availability rules shared by standalone Docker and the host helper."""
import socket
import ssl
import time
from http.client import HTTPConnection, HTTPSConnection, HTTPException
from urllib.parse import urlsplit


def check_service(target):
    href, (url, settings) = target
    started = time.monotonic()
    status = None
    failure = None
    try:
        address = urlsplit(url)
        connection_type = HTTPSConnection if address.scheme == 'https' else HTTPConnection
        connection = connection_type(address.hostname, address.port, timeout=settings.get("timeoutSeconds", 3))
        try:
            path = address.path or '/'
            if address.query:
                path += '?' + address.query
            connection.request('GET', path)
            status = connection.getresponse().status
        finally:
            connection.close()
    except socket.gaierror:
        failure = "dns"
    except TimeoutError:
        failure = "timeout"
    except ssl.SSLError:
        failure = "tls"
    except HTTPException:
        failure = "protocol"
    except (OSError, ValueError):
        failure = "connection"
    expected = settings.get("expectedStatuses")
    if status is not None:
        accepted = status in expected if expected else 200 <= status < 400 or status in (401, 403)
        failure = None if accepted else "http"
    return href, {
        "available": failure is None,
        "failure": failure,
        "status": status,
        "latency_ms": round(1000 * (time.monotonic() - started)) if status is not None else None,
        "failure_threshold": settings.get("failureThreshold", 1),
    }


def configured_targets(groups):
    targets = {}
    for group in groups:
        for entries in group.values():
            for entry in entries:
                for service in entry.values():
                    href = service.get("href")
                    monitor = service.get("siteMonitor")
                    if href and monitor is not False:
                        settings = monitor if isinstance(monitor, dict) else {}
                        url = monitor if isinstance(monitor, str) else settings.get("url", href)
                        targets[href] = (url, settings)
    return targets


def check_targets(groups, pool):
    return dict(pool.map(check_service, configured_targets(groups).items()))


def stamp_checks(results, previous, updated_at):
    checks = {}
    for href, result in results.items():
        old = previous.get(href, {})
        failed = not result["available"]
        failures = old.get("failures", 0) + 1 if failed else 0
        first_failed = (old.get("first_failed_at") or old.get("unavailable_since") or updated_at) if failed else None
        threshold = result["failure_threshold"]
        unavailable = failed and (failures >= threshold or old.get("unavailable_since") is not None)
        checks[href] = {
            **result,
            "available": not unavailable,
            "failures": failures,
            "first_failed_at": first_failed,
            "updated_at": updated_at,
            "unavailable_since": first_failed if unavailable else None,
        }
    return checks
