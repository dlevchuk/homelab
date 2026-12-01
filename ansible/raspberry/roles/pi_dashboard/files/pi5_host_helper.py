#!/usr/bin/python3
"""Local socket for host telemetry, container status and fixed fan commands."""
import json
import os
import socketserver
import sqlite3
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection, HTTPSConnection, HTTPException
from urllib.parse import urlsplit
from http.server import BaseHTTPRequestHandler
import pi5_dashboard_history as history
from dashboard_config import read_config
from pi5_host_metrics import read_cpu_times, read_host_usage, read_metrics

SOCKET = os.environ.get('DASHBOARD_HOST_SOCKET', '/run/pi5-dashboard-host/api.sock')
CONFIG_FILE = os.environ.get('DASHBOARD_CONFIG', '/opt/pi5-dashboard/config/dashboard.json')
PI5_HARDWARE = os.environ.get('DASHBOARD_PI5_HARDWARE', '1') == '1'
container_usage = {}
container_sample = None
container_sample_stale = False
host_usage = None
host_sample_stale = False
service_checks = {}


def refresh_container_usage():
    global container_usage, container_sample, container_sample_stale, host_usage, host_sample_stale
    previous_cpu = None
    while True:
        if previous_cpu is None:
            try:
                previous_cpu = read_cpu_times()
            except (OSError, ValueError, IndexError):
                pass
        try:
            result = subprocess.run(
                ['/usr/bin/docker', 'stats', '--no-stream', '--format', '{{json .}}'],
                capture_output=True, text=True, check=True, timeout=8,
            )
            rows = [json.loads(line) for line in result.stdout.splitlines()]
            container_usage = {
                row['Name']: {
                    'cpu': row['CPUPerc'],
                    'memory': row['MemUsage'].split(' / ', 1)[0],
                    'rx': row['NetIO'].split(' / ', 1)[0],
                    'tx': row['NetIO'].split(' / ', 1)[1],
                }
                for row in rows
            }
            container_sample = int(time.time())
            container_sample_stale = False
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError):
            container_sample_stale = True
        try:
            current_cpu = read_cpu_times()
            usage = read_host_usage(previous_cpu or current_cpu, current_cpu)
            previous_cpu = current_cpu
            now = int(time.time())
            host_usage = {**usage, "updated_at": now}
            ram = usage["ram"]
            host_sample_stale = False
            try:
                history.record_resources(now, usage["cpu_percent"], round(100 * ram["used"] / ram["total"], 1))
            except sqlite3.Error as error:
                print(f"Host sample history unavailable: {error}", flush=True)
        except (OSError, ValueError, KeyError, IndexError):
            host_sample_stale = True
        time.sleep(15)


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


def refresh_service_checks():
    global service_checks
    with ThreadPoolExecutor(max_workers=4) as pool:
        while True:
            try:
                _, groups, _ = read_config(CONFIG_FILE)
                targets = {}
                for group in groups:
                    for entries in group.values():
                        for entry in entries or []:
                            for service in entry.values():
                                href = service.get('href', '')
                                if service.get('siteMonitor') is False:
                                    continue
                                url = service.get('siteMonitor') or href
                                if href and url.startswith(('http://', 'https://')):
                                    targets[href] = url
                results = dict(pool.map(check_service, targets.items()))
                updated_at = int(time.time())
                try:
                    started = history.record_checks(results, updated_at)
                except sqlite3.Error as error:
                    print(f"Service incident history unavailable: {error}", flush=True)
                    started = {href: check['unavailable_since'] for href, check in service_checks.items()}
                service_checks = {
                    href: {
                        **check,
                        'updated_at': updated_at,
                        'unavailable_since': None if check['available'] else (started.get(href) or updated_at),
                    }
                    for href, check in results.items()
                }
            except (OSError, ValueError):
                pass
            time.sleep(45)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == '/status':
            self.reply(read_metrics() if PI5_HARDWARE else read_metrics(include_pins=False))
        elif self.path == '/resources':
            try:
                samples = history.recent_resources(int(time.time()))
            except sqlite3.Error:
                samples = None
            self.reply({'resources': host_usage, 'history': samples, 'stale': host_sample_stale})
        elif self.path == '/checks':
            try:
                incidents = history.recent_incidents(int(time.time()))
            except sqlite3.Error:
                incidents = None
            self.reply({'checks': service_checks, 'incidents': incidents})
        elif self.path == '/containers':
            try:
                result = subprocess.run(
                    ['/usr/bin/docker', 'ps', '--all', '--format', '{{json .}}'],
                    capture_output=True, text=True, check=True, timeout=2,
                )
                containers = [json.loads(line) for line in result.stdout.splitlines()]
            except (OSError, subprocess.SubprocessError, ValueError):
                self.reply({'error': 'Container status unavailable'}, 503)
                return
            usage = container_usage
            self.reply({'containers': [
                {'name': item['Names'], 'state': item['State'], 'status': item['Status'],
                 **(usage.get(item['Names'], {}) if item['State'] == 'running' else {})}
                for item in containers
            ], 'updated_at': container_sample, 'stale': container_sample_stale})
        else:
            self.reply({'error': 'Not found'}, 404)

    def do_POST(self):
        if not PI5_HARDWARE or self.path != '/fan':
            self.reply({'error': 'Not found'}, 404)
            return
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 128:
                raise ValueError('Invalid length')
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict) or payload.get('mode') not in ('auto', 'on', 'off'):
                raise ValueError('Invalid mode')
        except (ValueError, UnicodeError):
            self.reply({'error': 'Invalid fan command'}, 400)
            return
        try:
            subprocess.run(['/usr/local/sbin/pi5-fan-control', payload['mode']], check=True, timeout=3)
        except (OSError, subprocess.SubprocessError):
            self.reply({'error': 'Fan control unavailable'}, 503)
            return
        self.reply({'ok': True})

    def reply(self, data, status=200):
        content = json.dumps(data).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def log_message(self, *args):
        pass


class Server(socketserver.UnixStreamServer):
    def get_request(self):
        request, _ = super().get_request()
        request.settimeout(5)
        return request, ('localhost', 0)


if __name__ == '__main__':
    try:
        history.initialize()
    except sqlite3.Error as error:
        print(f"Dashboard history unavailable: {error}", flush=True)
    if os.path.exists(SOCKET):
        os.unlink(SOCKET)
    threading.Thread(target=refresh_container_usage, daemon=True, name='docker-stats').start()
    threading.Thread(target=refresh_service_checks, daemon=True, name='service-checks').start()
    with Server(SOCKET, Handler) as server:
        os.chmod(SOCKET, 0o660)
        server.serve_forever()
