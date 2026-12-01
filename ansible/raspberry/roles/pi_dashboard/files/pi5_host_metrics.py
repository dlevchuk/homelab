"""Host-only telemetry; importing this module never acquires GPIO lines."""
from pathlib import Path
import shutil
import subprocess

def get_gpio_status():
    try:
        output = subprocess.check_output(
            ["/usr/bin/pinctrl", "get", "0-27"], text=True, timeout=1,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return {}

    states = {}
    for line in output.splitlines():
        pin, separator, description = line.partition(":")
        config, divider, signal = description.partition("|")
        fields = config.split()
        levels = signal.split()
        if separator and divider and pin.strip().isascii() and pin.strip().isdigit() and fields and levels:
            mode = fields[0].lower()
            level = levels[0].lower()
            if mode.isascii() and mode.isalnum() and level in {"hi", "lo", "--"}:
                states[int(pin)] = {"mode": mode, "level": level}
    return states


def read_uptime_seconds(proc=Path("/proc")):
    return int(float((proc / "uptime").read_text().split()[0]))


def read_cpu_temp():
    try:
        return round(int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000, 1)
    except (OSError, ValueError):
        try:
            output = subprocess.check_output(["vcgencmd", "measure_temp"], text=True,
                                             timeout=1, stderr=subprocess.DEVNULL)
            return float(output.strip().removeprefix("temp=").removesuffix("'C"))
        except (OSError, ValueError, subprocess.SubprocessError):
            return None


def read_throttled():
    try:
        value = subprocess.check_output(["vcgencmd", "get_throttled"], text=True,
                                        timeout=1, stderr=subprocess.DEVNULL).strip()
        return hex(int(value.removeprefix("throttled="), 16))
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def read_metrics(include_pins=True):
    temperature = read_cpu_temp()
    cpu_temp = None if temperature is None else f"{temperature:.1f}"

    # 2. Fan status
    fan_state = None
    fan_pwm = None
    fan_rpm = None
    try:
        fans = [
            device for device in Path("/sys/class/thermal").glob("cooling_device*")
            if (device / "type").read_text().strip() == "pwm-fan"
        ]
        if len(fans) == 1:
            fan_state = int((fans[0] / "cur_state").read_text())
    except (OSError, ValueError):
        pass
    try:
        for device in Path("/sys/class/hwmon").glob("hwmon*"):
            if (device / "name").read_text().strip() == "pwmfan":
                fan_pwm = int((device / "pwm1").read_text())
                fan_rpm = int((device / "fan1_input").read_text())
                break
    except (OSError, ValueError):
        pass

    # 3. Uptime
    uptime_str = "-"
    try:
        minutes = read_uptime_seconds() // 60
        hours, minutes = divmod(minutes, 60)
        uptime_str = f"{hours}h {minutes}m"
    except (OSError, ValueError, IndexError):
        pass

    return {"gpio": get_gpio_status() if include_pins else {}, "cpu_temp": cpu_temp,
            "fan_state": fan_state, "fan_pwm": fan_pwm, "fan_rpm": fan_rpm,
            "uptime": uptime_str, "throttled": read_throttled()}


def read_cpu_times(proc=Path("/proc")):
    fields = (proc / "stat").read_text().splitlines()[0].split()
    times = [int(value) for value in fields[1:9]]
    return sum(times), times[3] + times[4]


def read_host_usage(previous, current, proc=Path("/proc"), disk_path="/"):
    total = current[0] - previous[0]
    idle = current[1] - previous[1]
    cpu_percent = round(100 * (total - idle) / total, 1) if total > 0 else None

    memory = {}
    for line in (proc / "meminfo").read_text().splitlines():
        name, _, value = line.partition(":")
        if name in ("MemTotal", "MemAvailable"):
            memory[name] = int(value.split()[0]) * 1024
    disk = shutil.disk_usage(disk_path)
    return {
        "cpu_percent": cpu_percent,
        "load_average": tuple(float(value) for value in (proc / "loadavg").read_text().split()[:3]),
        "uptime_seconds": read_uptime_seconds(proc),
        "ram": {"used": memory["MemTotal"] - memory["MemAvailable"], "total": memory["MemTotal"]},
        "disk": {"used": disk.used, "total": disk.total},
    }
