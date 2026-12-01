"""Expose only the Docker reads required by the dashboard on a private volume."""
import http.client
import os
from pathlib import Path
import re
import signal
import sys
import socketserver
from http.server import BaseHTTPRequestHandler

from docker_metrics import LIST, UnixHTTPConnection

STATS_PATH = re.compile(r"/containers/[a-f0-9]{64}/stats\?stream=false&one-shot=true$")


def allowed_path(path):
    return path == LIST or STATS_PATH.fullmatch(path) is not None


class Handler(BaseHTTPRequestHandler):
    timeout = 5

    def do_GET(self):
        if not allowed_path(self.path):
            self.send_error(404)
            return
        upstream = UnixHTTPConnection("/var/run/docker.sock")
        try:
            upstream.request("GET", self.path)
            response = upstream.getresponse()
            body = response.read()
        except (OSError, http.client.HTTPException):
            self.send_error(502)
            return
        finally:
            upstream.close()
        self.send_response(response.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def address_string(self):
        return "dashboard"

    def log_message(self, *args):
        pass


class Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True


def main():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    path = Path("/run/docker-metrics/api.sock")
    path.unlink(missing_ok=True)
    with Server(str(path), Handler) as server:
        os.chmod(path, 0o666)
        server.serve_forever()


if __name__ == "__main__":
    main()
