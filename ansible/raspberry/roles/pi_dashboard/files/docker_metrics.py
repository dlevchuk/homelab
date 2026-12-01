"""Read container summaries and one-shot stats through a restricted Unix socket."""
import http.client
import json
import socket

LIST = "/containers/json?all=1"
STATS = "/containers/{id}/stats?stream=false&one-shot=true"


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=5)
        self.socket_path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.socket_path)


def docker_request(socket_path, endpoint):
    with_connection = UnixHTTPConnection(socket_path)
    try:
        with_connection.request("GET", endpoint)
        response = with_connection.getresponse()
        if response.status != 200:
            raise OSError(f"Docker metrics HTTP {response.status}")
        return json.loads(response.read())
    finally:
        with_connection.close()


def usage_stats(stats, previous):
    cpu = stats.get("cpu_stats", {})
    cpu_total = cpu.get("cpu_usage", {}).get("total_usage")
    system_total = cpu.get("system_cpu_usage")
    counters = (cpu_total, system_total) if cpu_total is not None and system_total is not None else None
    usage = {}
    if counters and previous:
        container_delta = counters[0] - previous[0]
        system_delta = counters[1] - previous[1]
        if container_delta >= 0 and system_delta > 0:
            cpus = cpu.get("online_cpus") or len(cpu.get("cpu_usage", {}).get("percpu_usage", [])) or 1
            usage["cpu"] = f"{100 * container_delta / system_delta * cpus:.2f}%"
    memory = stats.get("memory_stats", {})
    if "usage" in memory:
        cache = memory.get("stats", {}).get("inactive_file", memory.get("stats", {}).get("total_inactive_file", 0))
        usage["memory"] = f'{max(memory["usage"] - cache, 0) / (1024 ** 2):.1f} MiB'
    networks = stats.get("networks", {})
    for direction in ("rx", "tx"):
        if networks:
            count = sum(interface.get(f"{direction}_bytes", 0) for interface in networks.values())
            usage[direction] = f'{count / (1024 ** 2):.2f} MiB'
    return usage, counters
