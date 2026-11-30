"""Expose the dashboard-owned WS2813 pair as one Home Assistant MQTT light."""
import json
import logging
import os
import signal
from threading import Event, Lock
from urllib.request import Request, urlopen

PREFIX = "pi5/ws2813"
COMMAND = PREFIX + "/set"
STATE = PREFIX + "/state"
AVAILABILITY = PREFIX + "/availability"
DISCOVERY = "homeassistant/light/pi5_ws2813/config"
DASHBOARD = "http://127.0.0.1:" + os.environ.get("DASHBOARD_PORT", "8080")
COLORS = ("r", "g", "b")
EFFECTS = ("Solid", "Rainbow")
OFF = "off"


def dashboard(path, payload=None):
    data = None if payload is None else json.dumps(payload).encode()
    request = Request(DASHBOARD + path, data=data, headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=4) as response:
        return json.load(response)


def led_state(status):
    if status["led_error"]:
        return None
    brightness = status["led_brightness"]
    return {
        "state": "OFF" if status["led_mode"] == OFF or brightness == 0 else "ON",
        "color_mode": "rgb",
        "color": dict(zip(COLORS, status["led_color"])),
        "brightness": brightness,
        "effect": "Rainbow" if status["led_mode"] == "rainbow" else "Solid",
    }


def apply_command(command, current):
    if not isinstance(command, dict) or command.get("state", "ON") not in ("ON", "OFF"):
        raise ValueError("Invalid light state")
    brightness = command.get("brightness", current["led_brightness"])
    if type(brightness) is not int or not 0 <= brightness <= 100:
        raise ValueError("Invalid brightness")
    color = command.get("color", dict(zip(COLORS, current["led_color"])))
    if not isinstance(color, dict) or any(type(color.get(key)) is not int or not 0 <= color[key] <= 255 for key in COLORS):
        raise ValueError("Invalid RGB color")
    effect = command.get("effect")
    if effect is not None and effect not in EFFECTS:
        raise ValueError("Unknown effect")
    if command.get("state") == "OFF" or brightness == 0 and "brightness" in command:
        dashboard("/api/leds/off", {})
        return
    if brightness == 0:
        brightness = 100
    if brightness != current["led_brightness"]:
        dashboard("/api/leds/brightness", {"value": brightness})
    if effect == "Rainbow":
        dashboard("/api/leds/rainbow", {})
    elif effect == "Solid" or "color" in command or current["led_mode"] == OFF:
        if "color" not in command and not any(color.values()):
            color = dict.fromkeys(COLORS, 255)
        dashboard("/api/leds/color", color)


def main():
    from paho.mqtt.client import CallbackAPIVersion, Client

    logging.basicConfig(level=logging.INFO)
    stop, connected = Event(), Event()
    lock = Lock()
    last = None
    client = Client(CallbackAPIVersion.VERSION2, client_id="pi5-ws2813")
    client.will_set(AVAILABILITY, "offline", qos=1, retain=True)

    def on_connect(mqtt, _userdata, _flags, reason, _properties):
        nonlocal last
        if reason != 0:
            return
        with lock:
            last = None
            mqtt.publish(AVAILABILITY, "offline", qos=1, retain=True)
            mqtt.publish(DISCOVERY, json.dumps({
                "name": "WS2813-2",
                "unique_id": "pi5_ws2813_pair",
                "schema": "json",
                "command_topic": COMMAND,
                "state_topic": STATE,
                "availability_topic": AVAILABILITY,
                "supported_color_modes": ["rgb"],
                "brightness": True,
                "brightness_scale": 100,
                "effect": True,
                "effect_list": list(EFFECTS),
                "transition": False,
                "device": {"identifiers": ["pi5_ws2813"], "name": "Pi 5 WS2813"},
            }), qos=1, retain=True)
            mqtt.subscribe(COMMAND)
            connected.set()

    def publish_state():
        nonlocal last
        try:
            state = led_state(dashboard("/api/leds/state"))
        except (OSError, KeyError, ValueError, TypeError):
            state = None
        if state == last:
            return
        if state is not None:
            client.publish(STATE, json.dumps(state), qos=1, retain=True)
        if (state is None) != (last is None):
            client.publish(AVAILABILITY, "online" if state is not None else "offline", qos=1, retain=True)
        last = state

    def on_message(_mqtt, _userdata, message):
        if message.retain or len(message.payload) > 1024:
            return
        with lock:
            try:
                apply_command(json.loads(message.payload), dashboard("/api/leds/state"))
            except (OSError, KeyError, ValueError, TypeError, RecursionError):
                logging.warning("WS2813 command rejected or failed")
            publish_state()

    client.on_connect = on_connect
    client.on_disconnect = lambda *_: connected.clear()
    client.on_message = on_message
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    client.connect_async("127.0.0.1")
    client.loop_start()
    try:
        while not stop.wait(2):
            if connected.is_set():
                with lock:
                    publish_state()
    finally:
        if connected.is_set():
            client.publish(AVAILABILITY, "offline", qos=1, retain=True).wait_for_publish(timeout=2)
        client.disconnect()
        client.loop_stop()


if __name__ == "__main__":
    main()
