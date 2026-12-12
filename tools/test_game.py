#!/usr/bin/env python3
"""Headless end-to-end test against a running server (no browser needed).

Plays whole games through the same websocket the dashboard uses and checks the
results: a team treating every condition at once wins, a team that does nothing loses,
a team that treats only some conditions hits the 4-minute cap, and the robot client (if
connected) answers pings.

    python tools/test_game.py                       # server on localhost:8090
    python tools/test_game.py --server 192.168.8.122:8090 --only perfect
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time

import websockets


class Player:
    def __init__(self, url):
        self.url = url
        self.snap = {}
        self.events = []
        self.ws = None

    async def __aenter__(self):
        self.ws = await websockets.connect(self.url, max_size=2 ** 22)
        self.reader = asyncio.create_task(self._read())
        await asyncio.sleep(0.5)
        return self

    async def __aexit__(self, *a):
        self.reader.cancel()
        await self.ws.close()

    async def _read(self):
        async for raw in self.ws:
            m = json.loads(raw)
            if m["type"] == "snapshot":
                self.snap = m
            else:
                self.events.append((time.monotonic(), m))

    async def cmd(self, c, **args):
        await self.ws.send(json.dumps({"cmd": c, "args": args}))

    async def sensor(self, **evt):
        await self.ws.send(json.dumps({"sensor": evt}))

    def says(self):
        return [m["id"] for _, m in self.events if m["type"] == "say"]


async def play(p: Player, style: str):
    """Drive the virtual sensors like a team of the given style until the game ends.

    Every condition is live at once, so a team works on several stations in parallel:
      perfect  every station at the same time                -> win
      partial  only CPR and the bleeding; the rest untreated -> timeup (hints for the rest)
      idle     nobody does anything                          -> lose
    """
    await p.cmd("reset")
    await asyncio.sleep(0.3)
    p.events.clear()
    await p.cmd("start", players=4)
    t_start = time.monotonic()
    cpr_next, administered, removed_at = 0.0, False, None
    stations = {"perfect": {"cpr", "wound", "fluids", "epipen", "splinter"},
                "partial": {"cpr", "wound"}, "idle": set()}[style]
    while True:
        await asyncio.sleep(0.05)
        s = p.snap
        if not s:
            continue
        if s["phase"] in ("DEBRIEF", "END") and s.get("outcome"):
            break
        if time.monotonic() - t_start > 480:       # story mode adds the practice round and stories
            raise RuntimeError("game did not end within 480 s")
        if s["phase"] != "ACTIVE":
            continue
        now, done = time.monotonic(), set(s["completed"])
        stations &= set(s["order"])               # story mode: only the patients' conditions are live
        if "cpr" in stations - done and now >= cpr_next:
            await p.sensor(station="cpr", type="press"); cpr_next = now + 60 / 110
        if "wound" in stations - done:
            await p.sensor(station="wound", type="reading", prox=700, covered=True)
        if "fluids" in stations - done and s["station_display"]["fluids"]["level"] < 60:
            await p.sensor(station="fluids", type="turn", delta=1)
        if "epipen" in stations - done:
            await p.sensor(station="epipen", type="imu", angle_deg=3, gyro_dps=4)
            if not administered:
                await p.cmd("epipen_administer", on=True); administered = True   # operator holds the button
        elif administered:
            await p.cmd("epipen_administer", on=False); administered = False
        if "splinter" in stations - done:
            removed_at = removed_at or now + 6.0                                  # tweezers take a moment
            if now >= removed_at:
                await p.cmd("splinter_removed")
    # let the debrief finish
    while p.snap.get("phase") != "END":
        await asyncio.sleep(0.2)
        if time.monotonic() - t_start > 520:
            break
    return p.snap, time.monotonic() - t_start


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default="localhost:8090")
    ap.add_argument("--only", choices=["ping", "health", "perfect", "idle", "partial"], action="append")
    a = ap.parse_args()
    url = f"ws://{a.server}/ws/dashboard"
    todo = a.only or ["ping", "health", "perfect", "idle", "partial"]
    ok = True
    async with Player(url) as p:
        if "ping" in todo:
            p.events.clear()
            await p.cmd("ping")
            await asyncio.sleep(1.0)
            pong = [m for _, m in p.events if m["type"] == "pong"]
            robot = p.snap.get("robot", {})
            print(f"[ping] robot connected={robot.get('connected')} info={robot} pong={pong[:1]}")
        if "health" in todo:
            await p.cmd("reset"); await asyncio.sleep(0.3); p.events.clear()
            for v in (85, 45, 20, 60):
                await p.cmd("set_health", value=v); await asyncio.sleep(0.4)
            moods = [m["mood"] for _, m in p.events if m["type"] == "mood"]
            print(f"[health] mood changes: {moods}")
            good = moods[:3] == ["concerned", "urgent", "calm"]   # 85 -> 45 -> 20 -> 60 (60 counts as calm)
            print("  ✓ moods follow health" if good else "  ✗ unexpected moods")
            ok &= good
        await p.cmd("sensor_mode", value="demo")      # the test drives virtual sensors
        for style, expect in (("perfect", "win"), ("idle", "lose"), ("partial", "timeup")):
            if style not in todo:
                continue
            snap, wall = await play(p, style)
            n_say = len(p.says())
            mistakes = snap.get("mistakes")
            line = (f"[{style}] outcome={snap.get('outcome')} tokens={snap.get('tokens')} "
                    f"health={snap.get('health')} session_clock={snap.get('elapsed')}s wall={wall:.0f}s "
                    f"lines={n_say} mistakes={mistakes}")
            story = (snap.get("story") or {}).get("enabled")
            good = snap.get("outcome") == expect and (story or snap.get("elapsed", 999) <= 240.5)
            print(("✓ " if good else "✗ ") + line)
            if style == "partial":
                hints = [x for x in p.says() if "hint" in x]
                print(f"   hints spoken: {hints}")
                good &= any(h.split("_")[0] in ("fluids", "epipen", "splinter") for h in hints)
            if style == "perfect":
                good &= snap.get("tokens") == len(snap.get("order", [])) and len(snap.get("badges", [])) >= 1
            ok &= good
    print("ALL OK" if ok else "SOME CHECKS FAILED")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    asyncio.run(main())
