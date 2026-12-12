"""Optional MQTT bridge (Section 4.2: Pi publishes to drh3/station/<name>/event).

Enabled automatically when paho-mqtt is installed AND a broker answers at
MQTT_HOST (env, default localhost:1883). Otherwise the Pi can use /ws/sensors or
POST /api/sensor instead; the event JSON is identical.
"""

from __future__ import annotations

import asyncio
import json
import os


def start_mqtt_bridge(engine, cfg: dict, loop: asyncio.AbstractEventLoop) -> None:
    import paho.mqtt.client as mqtt  # raises ImportError if not installed -> bridge off

    host = os.environ.get("MQTT_HOST", "localhost")
    port = int(os.environ.get("MQTT_PORT", "1883"))

    def on_connect(client, userdata, flags, *rest):
        client.subscribe("drh3/station/+/event")
        print(f"[mqtt] subscribed to drh3/station/+/event on {host}:{port}")

    def on_message(client, userdata, m):
        try:
            evt = json.loads(m.payload.decode())
            evt.setdefault("station", m.topic.split("/")[2])
            asyncio.run_coroutine_threadsafe(engine.sensor(evt, source="mqtt"), loop)
        except Exception as exc:
            print("[mqtt] bad message", exc)

    try:
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    except AttributeError:
        client = mqtt.Client()
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(host, port, keepalive=30)   # raises if no broker -> bridge off
    client.loop_start()

    async def _publish_leds():
        # light every untreated station's LED: drh3/station/<name>/led  {"on": true}
        last = None
        while True:
            await asyncio.sleep(0.5)
            cur = tuple(st for st in cfg["game"]["challenge_order"]
                        if engine.phase == "ACTIVE" and st not in engine.completed)
            if cur != last:
                for st in cfg["game"]["challenge_order"]:
                    client.publish(f"drh3/station/{st}/led", json.dumps({"on": st in cur}))
                last = cur

    loop.create_task(_publish_leds())
