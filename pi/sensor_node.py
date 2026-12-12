#!/usr/bin/env python3
"""Raspberry Pi 5 sensor node for Dr. H3-A1TH (direct I2C drivers, only needs smbus2 + websockets).

Reads the station sensors on the Qwiic chain and streams game events to the game server
(running on the laptop) over a websocket. The JSON is the same as the dashboard's
Virtual Sensors tab, so anything that works there works with the real props.

  Station   Part (I2C address)                     Events sent
  CPR       SparkFun Qwiic Button (0x6E)           {"station":"cpr","type":"press"}
  Wound     VCNL4040 proximity / distance (0x60)   {"station":"wound","type":"reading","prox":N,"covered":bool}
  Fluids    Adafruit seesaw rotary encoder (0x36)  {"station":"fluids","type":"turn","delta":N}
  EpiPen    LSM6DS3TR-C / LSM6DSL IMU (0x6A)       {"station":"epipen","type":"imu","angle_deg":A,"gyro_dps":G}
            (the "administer" hold button lives on the dashboard; the IMU only says how straight the pen is)
  Splinter  MPR121 capacitive touch (0x5A)         {"station":"splinter","type":"touch"|"release","pad":"edge","electrode":7}
            pads 7 and 10 = skin around the wound; removing the splinter is a dashboard (Wizard-of-Oz) button

Usage (on the Pi):
  python3 pi/sensor_node.py --scan                        # which sensors answer
  python3 pi/sensor_node.py --monitor                     # live readings, no server needed
  python3 pi/sensor_node.py --calibrate wound             # set the "covered at ~1 inch" threshold
  python3 pi/sensor_node.py --calibrate epipen            # hold the pen straight up/down to set "vertical"
  python3 pi/sensor_node.py --server ws://LAPTOP_IP:8090/ws/sensors?source=pi
  python3 pi/sensor_node.py --fake --server ...           # no props: plausible events for the live station

Calibration is saved next to this file in pi_calibration.json.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import random
import struct
import sys
import threading
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
CAL_PATH = os.path.join(HERE, "pi_calibration.json")

DEFAULT_CAL = {
    # VCNL4040 proximity counts at/above which the wound counts as covered (~1 inch).
    # Run --calibrate wound to measure this for your gauze and lighting.
    "wound_prox_covered": 300,
    # Unit gravity vector seen by the IMU when the EpiPen is held straight up and down.
    "epipen_vertical": [0.0, 0.0, 1.0],
    # MPR121 electrodes wired to the skin around the wound (touching them = "Ouch!").
    "edge_pads": [7, 10],
    # Flip to -1 if turning the IV knob clockwise lowers the fluid level.
    "encoder_sign": 1,
}

ADDR = {"button": 0x6E, "vcnl": 0x60, "encoder": 0x36, "imu": 0x6A, "mpr": 0x5A}


def load_cal() -> dict:
    cal = dict(DEFAULT_CAL)
    try:
        with open(CAL_PATH) as f:
            cal.update(json.load(f))
    except FileNotFoundError:
        pass
    except Exception as e:
        print("[pi] could not read calibration:", e)
    return cal


def save_cal(cal: dict) -> None:
    with open(CAL_PATH, "w") as f:
        json.dump(cal, f, indent=2)
    print(f"[pi] saved {CAL_PATH}")


# =============================================================================
# Minimal I2C drivers (registers from the datasheets)
# =============================================================================
class QwiicButton:
    """SparkFun Qwiic Button: reg 0x00 ID (0x5D), 0x03 status (bit2 = pressed), 0x19 LED brightness."""

    def __init__(self, bus, addr):
        self.bus, self.addr = bus, addr
        if bus.read_byte_data(addr, 0x00) != 0x5D:
            raise OSError("not a Qwiic Button")

    def pressed(self) -> bool:
        return bool(self.bus.read_byte_data(self.addr, 0x03) & 0x04)

    def led(self, brightness: int) -> None:
        self.bus.write_byte_data(self.addr, 0x19, max(0, min(255, brightness)))


class VCNL4040:
    """Proximity sensor: bigger counts = closer. 16-bit mode, 8T integration, 200 mA LED."""

    def __init__(self, bus, addr):
        self.bus, self.addr = bus, addr
        if bus.read_word_data(addr, 0x0C) != 0x0186:
            raise OSError("not a VCNL4040")
        bus.write_word_data(addr, 0x03, 0x080E)  # PS_CONF1: IT=8T, PS on | PS_CONF2: 16-bit output
        bus.write_word_data(addr, 0x04, 0x0700)  # PS_CONF3 default | PS_MS: LED current 200 mA

    def prox(self) -> int:
        return self.bus.read_word_data(self.addr, 0x08)


class SeesawEncoder:
    """Adafruit I2C QT rotary encoder (seesaw firmware). Encoder base 0x11, position reg 0x30."""

    def __init__(self, bus, addr):
        from smbus2 import i2c_msg
        self.bus, self.addr, self.msg = bus, addr, i2c_msg
        hw = self._read(0x00, 0x01, 1)[0]
        if hw not in (0x55, 0x84, 0x85, 0x86, 0x87, 0x88, 0x89):
            raise OSError(f"unexpected seesaw id 0x{hw:02x}")

    def _read(self, base, reg, n):
        self.bus.i2c_rdwr(self.msg.write(self.addr, [base, reg]))
        time.sleep(0.005)
        rd = self.msg.read(self.addr, n)
        self.bus.i2c_rdwr(rd)
        return list(rd)

    def position(self) -> int:
        return struct.unpack(">i", bytes(self._read(0x11, 0x30, 4)))[0]


class LSM6:
    """LSM6DS3TR-C / LSM6DSL / LSM6DS3 / LSM6DSOX: accel 104 Hz +-4 g, gyro 104 Hz 500 dps."""

    def __init__(self, bus, addr):
        self.bus, self.addr = bus, addr
        who = bus.read_byte_data(addr, 0x0F)
        if who not in (0x69, 0x6A, 0x6C):
            raise OSError(f"unexpected IMU id 0x{who:02x}")
        self.who = who
        bus.write_byte_data(addr, 0x10, 0x48)  # CTRL1_XL: 104 Hz, +-4 g
        bus.write_byte_data(addr, 0x11, 0x44)  # CTRL2_G: 104 Hz, 500 dps
        bus.write_byte_data(addr, 0x12, 0x44)  # CTRL3_C: block data update + auto-increment

    def _vec(self, reg, scale):
        d = self.bus.read_i2c_block_data(self.addr, reg, 6)
        return [v * scale for v in struct.unpack("<hhh", bytes(d))]

    def accel_g(self):
        return self._vec(0x28, 0.122 / 1000.0)    # 0.122 mg/LSB at +-4 g

    def gyro_dps(self):
        return self._vec(0x22, 17.5 / 1000.0)     # 17.5 mdps/LSB at 500 dps


class MPR121:
    """12-electrode capacitive touch (Adafruit init sequence)."""

    def __init__(self, bus, addr, touch=12, release=6):
        self.bus, self.addr = bus, addr
        w = lambda r, v: bus.write_byte_data(addr, r, v)
        w(0x80, 0x63)                      # soft reset
        time.sleep(0.01)
        w(0x5E, 0x00)                      # stop mode to configure
        if bus.read_byte_data(addr, 0x5D) != 0x24:
            raise OSError("not an MPR121")
        for i in range(12):
            w(0x41 + 2 * i, touch)
            w(0x42 + 2 * i, release)
        for r, v in ((0x2B, 0x01), (0x2C, 0x01), (0x2D, 0x0E), (0x2E, 0x00), (0x2F, 0x01), (0x30, 0x05),
                     (0x31, 0x01), (0x32, 0x00), (0x33, 0x00), (0x34, 0x00), (0x35, 0x00),
                     (0x5B, 0x00), (0x5C, 0x10), (0x5D, 0x20)):
            w(r, v)
        w(0x5E, 0x8F)                      # run, baseline tracking, all 12 electrodes

    def touched(self) -> int:
        return self.bus.read_word_data(self.addr, 0x00) & 0x0FFF


class Sensors:
    def __init__(self, verbose=True):
        from smbus2 import SMBus
        self.bus = SMBus(1)
        self.lock = threading.Lock()
        self.button = self.vcnl = self.encoder = self.imu = self.mpr = None
        self.found, self.missing = [], []
        for name, cls, label in (("button", QwiicButton, "CPR button"), ("vcnl", VCNL4040, "wound distance"),
                                 ("encoder", SeesawEncoder, "IV rotary encoder"), ("imu", LSM6, "EpiPen IMU"),
                                 ("mpr", MPR121, "splinter touch")):
            try:
                setattr(self, name, cls(self.bus, ADDR[name]))
                self.found.append(f"{label} @0x{ADDR[name]:02X}")
            except Exception as e:
                self.missing.append(f"{label} @0x{ADDR[name]:02X} ({e.__class__.__name__}: {e})")
        if verbose:
            print("[pi] found:   " + (", ".join(self.found) or "none"))
            if self.missing:
                print("[pi] missing: " + "; ".join(self.missing))

    def epipen_angle(self, vertical) -> tuple[float, float, list]:
        a = self.imu.accel_g()
        g = self.imu.gyro_dps()
        mag = math.sqrt(sum(x * x for x in a)) or 1.0
        ref = vertical
        rmag = math.sqrt(sum(x * x for x in ref)) or 1.0
        cosang = sum(x * y for x, y in zip(a, ref)) / (mag * rmag)
        angle = math.degrees(math.acos(max(-1.0, min(1.0, cosang))))
        return angle, math.sqrt(sum(x * x for x in g)), [x / mag for x in a]


# =============================================================================
class Node:
    def __init__(self, args):
        self.args = args
        self.cal = load_cal()
        self.queue: asyncio.Queue | None = None
        self.loop = None
        self.active = None
        self.completed: list = []      # conditions already treated (all run at the same time)
        self.fluid_level = 0.0
        self.phase = "IDLE"

    def emit(self, evt: dict):
        if self.args.verbose and evt.get("station") != "heartbeat":
            print("[pi] ->", evt)
        if self.loop:
            self.loop.call_soon_threadsafe(self.queue.put_nowait, evt)

    def poll_state(self):
        url = self.args.server.replace("ws://", "http://").replace("wss://", "https://").split("/ws/")[0] + "/api/state"
        while True:
            try:
                with urllib.request.urlopen(url, timeout=2) as r:
                    s = json.loads(r.read())
                self.phase, self.active = s.get("phase"), s.get("station")
                self.completed = s.get("completed") or []
                self.fluid_level = float(((s.get("station_display") or {}).get("fluids") or {}).get("level", 0))
            except Exception:
                pass
            time.sleep(1.0)

    def heartbeat(self):
        while True:
            self.emit({"station": "heartbeat"})
            time.sleep(2.0)

    def hardware(self, s: Sensors):
        cal = self.cal
        edge = set(cal["edge_pads"])
        last_btn = False
        last_enc = s.encoder.position() if s.encoder else 0
        last_touch = 0
        last_slow = 0.0
        last_led = None
        errors = 0
        while True:
            now = time.monotonic()
            try:
                if s.button:
                    p = s.button.pressed()
                    if p and not last_btn:
                        self.emit({"station": "cpr", "type": "press"})
                    last_btn = p
                    led = self.phase == "ACTIVE" and "cpr" not in self.completed
                    if led != last_led:
                        s.button.led(80 if led else 0)
                        last_led = led
                if s.mpr:
                    bits = s.mpr.touched()
                    changed = bits ^ last_touch
                    for pad in range(12):
                        if changed & (1 << pad) and pad in edge:
                            typ = "touch" if bits & (1 << pad) else "release"
                            self.emit({"station": "splinter", "type": typ, "pad": "edge", "electrode": pad})
                    last_touch = bits
                if now - last_slow >= 0.1:          # 10 Hz for encoder, distance, IMU
                    last_slow = now
                    if s.encoder:
                        pos = s.encoder.position()
                        if pos != last_enc:
                            self.emit({"station": "fluids", "type": "turn",
                                       "delta": int(pos - last_enc) * cal["encoder_sign"]})
                            last_enc = pos
                    if s.vcnl:
                        pr = s.vcnl.prox()
                        self.emit({"station": "wound", "type": "reading", "prox": pr,
                                   "covered": pr >= cal["wound_prox_covered"]})
                    if s.imu:
                        ang, gyro, _ = s.epipen_angle(cal["epipen_vertical"])
                        self.emit({"station": "epipen", "type": "imu", "angle_deg": round(ang, 1),
                                   "gyro_dps": round(gyro, 1)})
                errors = 0
            except OSError as e:
                errors += 1
                if errors in (1, 100, 1000):
                    print(f"[pi] I2C read error ({errors}): {e}")
                time.sleep(0.05)
            time.sleep(0.005)

    def fake(self):
        # every condition is live at once: work on each untreated one for a few seconds in turn
        order = ["cpr", "wound", "fluids", "epipen"]
        k, switch_at = 0, 0.0
        while True:
            todo = [c for c in order if c not in self.completed] if self.phase == "ACTIVE" else []
            if todo and time.monotonic() >= switch_at:
                k, switch_at = k + 1, time.monotonic() + 8.0
            st = todo[k % len(todo)] if todo else None
            if st == "fluids" and self.fluid_level >= 62:
                st = None
            if st == "cpr":
                self.emit({"station": "cpr", "type": "press"})
                time.sleep(60 / random.choice([105, 110, 115]))
                continue
            if st == "wound":
                self.emit({"station": "wound", "type": "reading", "prox": 900, "covered": True})
            elif st == "fluids":
                self.emit({"station": "fluids", "type": "turn", "delta": 1})
            elif st == "epipen":
                self.emit({"station": "epipen", "type": "imu", "angle_deg": 5.0, "gyro_dps": 4.0})
            time.sleep(0.25)

    async def run(self):
        import websockets
        self.loop = asyncio.get_running_loop()
        self.queue = asyncio.Queue()
        threading.Thread(target=self.poll_state, daemon=True).start()
        threading.Thread(target=self.heartbeat, daemon=True).start()
        if self.args.fake:
            threading.Thread(target=self.fake, daemon=True).start()
        else:
            threading.Thread(target=self.hardware, args=(Sensors(),), daemon=True).start()
        while True:
            try:
                async with websockets.connect(self.args.server, ping_interval=10) as ws:
                    print("[pi] connected to", self.args.server)
                    while True:
                        await ws.send(json.dumps(await self.queue.get()))
            except (OSError, websockets.exceptions.WebSocketException) as e:
                print(f"[pi] server not reachable ({e.__class__.__name__}); retrying in 2 s")
                while not self.queue.empty():
                    self.queue.get_nowait()
                await asyncio.sleep(2)


# =============================================================================
def monitor(cal):
    s = Sensors()
    last_enc = s.encoder.position() if s.encoder else 0
    print("Ctrl+C to stop.  prox>=%d counts as covered; angle is degrees from your calibrated vertical."
          % cal["wound_prox_covered"])
    while True:
        parts = []
        try:
            if s.button:
                parts.append("button=" + ("DOWN" if s.button.pressed() else "up  "))
            if s.vcnl:
                pr = s.vcnl.prox()
                parts.append(f"prox={pr:5d}{'*' if pr >= cal['wound_prox_covered'] else ' '}")
            if s.encoder:
                pos = s.encoder.position()
                parts.append(f"encoder={pos:4d}")
            if s.imu:
                ang, gyro, _ = s.epipen_angle(cal["epipen_vertical"])
                parts.append(f"tilt={ang:5.1f}deg gyro={gyro:5.0f}")
            if s.mpr:
                bits = s.mpr.touched()
                pads = [str(p) for p in range(12) if bits & (1 << p)]
                parts.append("touch=" + (",".join(pads) or "-"))
        except OSError as e:
            parts.append(f"I2C error: {e}")
        print("  ".join(parts), flush=True)
        time.sleep(0.3)


def calibrate(what, cal):
    s = Sensors()
    if what == "wound":
        if not s.vcnl:
            sys.exit("VCNL4040 not found")
        def sample(sec):
            vals, end = [], time.time() + sec
            while time.time() < end:
                vals.append(s.vcnl.prox()); time.sleep(0.05)
            vals.sort()
            return vals[len(vals) // 2]
        input("1) Leave the wound UNCOVERED, then press Enter...")
        open_v = sample(2)
        input("2) Hold the gauze/hand about 1 inch above the sensor, then press Enter...")
        inch_v = sample(2)
        thr = int(open_v + 0.8 * (inch_v - open_v)) if inch_v > open_v else inch_v
        print(f"uncovered={open_v}  at 1 inch={inch_v}  -> threshold {thr}")
        cal["wound_prox_covered"] = max(thr, open_v + 5)
        save_cal(cal)
    elif what == "epipen":
        if not s.imu:
            sys.exit("IMU not found")
        input("Hold the EpiPen perfectly straight up and down (as when injecting), then press Enter...")
        acc = [0.0, 0.0, 0.0]
        for _ in range(40):
            a = s.imu.accel_g()
            acc = [x + y for x, y in zip(acc, a)]
            time.sleep(0.02)
        mag = math.sqrt(sum(x * x for x in acc)) or 1.0
        cal["epipen_vertical"] = [round(x / mag, 4) for x in acc]
        print("vertical =", cal["epipen_vertical"])
        save_cal(cal)
    else:
        sys.exit("calibrate wound | epipen")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--server", default=os.environ.get("DRH3_SENSOR_URL", "ws://localhost:8090/ws/sensors?source=pi"))
    ap.add_argument("--fake", action="store_true", help="no hardware; plausible events for the live station")
    ap.add_argument("--scan", action="store_true", help="list detected sensors and exit")
    ap.add_argument("--monitor", action="store_true", help="print live readings (no server)")
    ap.add_argument("--calibrate", choices=["wound", "epipen"])
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    import signal
    signal.signal(signal.SIGINT, lambda *a: (print("\n[pi] stopped"), os._exit(0)))   # Ctrl+C always quits
    cal = load_cal()
    try:
        if args.scan:
            Sensors()
        elif args.monitor:
            monitor(cal)
        elif args.calibrate:
            calibrate(args.calibrate, cal)
        else:
            if not args.server.startswith("ws"):
                args.server = f"ws://{args.server}:8090/ws/sensors?source=pi" if ":" not in args.server \
                    else f"ws://{args.server}/ws/sensors?source=pi"
            asyncio.run(Node(args).run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
