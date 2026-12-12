"""Dr. H3-A1TH game server.

Run:  python -m game.server            (from the repository root)
Then open http://<this-machine-ip>:8090 in a browser.

Websockets
  /ws/dashboard  dashboard <-> server  (snapshots, logs, speech; operator commands, virtual sensors)
  /ws/robot      robot/reachy_client.py <-> server  (behaviour commands; hello/pong/speech acks)
  /ws/sensors    Raspberry Pi 5 sensor node -> server  (same JSON as the Virtual Sensors tab)
HTTP
  GET  /api/state      current snapshot
  POST /api/sensor     one sensor event (HTTP fallback for the Pi)
  POST /api/command    operator command {"cmd": "...", "args": {...}}
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import socket
import time
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .education import CurriculumAssistant, EducationServiceError
from .engine import GameEngine

ROOT = Path(__file__).resolve().parent.parent
CFG = json.loads((ROOT / "config.json").read_text())

dashboards: set[WebSocket] = set()
robots: set[WebSocket] = set()


async def _broadcast(group: set[WebSocket], msg: dict) -> None:
    if not group:
        return
    data = json.dumps(msg)
    dead = []
    for ws in list(group):
        try:
            await ws.send_text(data)
        except Exception:
            dead.append(ws)
    for ws in dead:
        group.discard(ws)


async def to_robot(msg: dict) -> None:
    await _broadcast(robots, msg)


async def to_dashboard(msg: dict) -> None:
    await _broadcast(dashboards, msg)


engine = GameEngine(CFG, to_robot, to_dashboard, ROOT / "logs")
education = CurriculumAssistant(ROOT / "education" / "curriculum.json")
education.allow_general_science = True


class EducationQuestion(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    station: str | None = None


async def _keep_ollama_warm() -> None:
    """Every 4 min, so a Learn question never waits for Ollama to reload the model."""
    while True:
        await asyncio.to_thread(education.keep_warm)
        await asyncio.sleep(240)


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(engine.run())
    warm = asyncio.create_task(_keep_ollama_warm())
    try:
        from .mqtt_bridge import start_mqtt_bridge   # optional (needs paho-mqtt + broker)
        start_mqtt_bridge(engine, CFG, asyncio.get_running_loop())
    except Exception as exc:
        print(f"[server] MQTT bridge off ({exc.__class__.__name__}: {exc}) - using websockets/HTTP only")
    yield
    task.cancel()
    warm.cancel()


app = FastAPI(title="Dr. H3-A1TH", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=ROOT / "dashboard"), name="static")


@app.get("/")
async def index():
    return FileResponse(ROOT / "dashboard" / "index.html")


@app.get("/rescue")
async def rescue_dashboard():
    """Student-facing rescue dashboard (all conditions at once); the operator console stays at /."""
    return FileResponse(ROOT / "dashboard" / "rescue.html")


@app.get("/api/state")
async def state():
    return JSONResponse(engine.snapshot())


@app.get("/api/config")
async def config():
    return JSONResponse(CFG)


@app.get("/api/education/sources")
async def education_sources():
    return JSONResponse(education.sources)


def spoken_text(answer: str) -> str:
    """Drop [1]-style citation labels so the robot doesn't read them aloud."""
    return re.sub(r"\s*\[\d+(?:\s*,\s*\d+)*\]", "", answer).strip()


@app.post("/api/education/ask")
async def education_ask(body: EducationQuestion):
    question = body.question.strip()
    if not question:
        raise HTTPException(status_code=422, detail="Question cannot be blank.")
    if body.station is not None and body.station not in CFG["game"]["challenge_order"]:
        raise HTTPException(status_code=422, detail="Unknown procedure.")
    try:
        result = await education.answer(question, body.station, engine.story_context())
    except EducationServiceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return JSONResponse(await speak_education(result, body.station))


async def speak_education(result: dict, station: str | None) -> dict:
    """Send an Ollama answer to the robot to speak (or mark it for dashboard speech)."""
    output = engine.speaker()
    if engine.robot_connected and (
        output == "dashboard" or engine.robot_info.get("tts") in (None, "none")
    ):
        await to_robot({"type": "listen_release"})
        result["speaker"] = "dashboard"
        return result
    while (engine.robot_connected and engine.phase not in ("IDLE", "END")
           and not engine.paused and engine.speaking()):
        await asyncio.sleep(0.1)
    if engine.robot_connected:
        engine.log(
            "education_speech",
            id="education",
            speaker="robot",
            characters=len(result["answer"]),
        )
        words = len(result["answer"].split())
        if engine.phase not in ("IDLE", "END"):       # asked mid-game: hold the game while Reachy answers
            engine.question_asked(0.6 + words / CFG["game"]["words_per_second"])
        await to_robot({
            "type": "say",
            "id": "education",
            "text": spoken_text(result["answer"]),
            "live": True,   # unscripted: robot uses the low-latency ElevenLabs model
            "duration": round(0.6 + words / CFG["game"]["words_per_second"], 2),
            "speaker": "robot",
            "gesture": "look",
            "gaze": station or "players",
        })
        result["speaker"] = "robot"
        if output == "both":
            result["speaker"] = "both"
    else:
        result["speaker"] = "dashboard"
    return result


# hands-free "Hey H3" listening on the robot mic (toggled from the Learn tab)
HANDS_FREE = {"on": False, "robot_ok": None}   # robot_ok: robot confirmed its mic is listening (None = unknown)


async def answer_heard(question: str) -> None:
    """A question the robot heard (hands-free or hold-to-talk): ask Ollama, speak the answer, show it on every dashboard."""
    try:
        station = engine.station if engine.phase == "ACTIVE" else None   # mid-game: about the current station
        result = await speak_education(await education.answer(question, station, engine.story_context()), station)
        await to_dashboard({"type": "education_answer", "question": question, **result})
    except Exception as exc:
        await to_robot({"type": "listen_release"})
        await to_dashboard({"type": "education_answer", "question": question, "error": str(exc)})


@app.post("/api/sensor")
async def sensor_http(req: Request):
    evt = await req.json()
    await engine.sensor(evt, source=evt.get("source", "http"))
    return {"ok": True}


@app.post("/api/command")
async def command_http(req: Request):
    body = await req.json()
    await engine.command(body.get("cmd", ""), body.get("args", {}))
    return {"ok": True}


@app.websocket("/ws/dashboard")
async def ws_dashboard(ws: WebSocket):
    await ws.accept()
    dashboards.add(ws)
    await ws.send_text(json.dumps({"type": "config", "config": CFG}))
    await ws.send_text(json.dumps({"type": "listen_auto", "on": HANDS_FREE["on"], "robot": engine.robot_connected,
                                   "mic_ok": HANDS_FREE["robot_ok"] if engine.robot_connected else None}))
    question_pause: int | None = None
    pause_timeout: asyncio.TimerHandle | None = None

    async def end_question_pause() -> None:
        nonlocal question_pause, pause_timeout
        if pause_timeout is not None:
            pause_timeout.cancel()
            pause_timeout = None
        revision, question_pause = question_pause, None
        if revision is not None and revision == engine.pause_revision and engine.paused:
            await engine.command("resume", {})

    try:
        while True:
            msg = json.loads(await ws.receive_text())
            if "sensor" in msg:
                await engine.sensor(msg["sensor"], source="virtual")
            elif "cmd" in msg:
                await engine.command(msg["cmd"], msg.get("args", {}))
            elif "mac_question" in msg:
                stage = msg["mac_question"]
                if stage == "done":
                    await end_question_pause()
                elif stage in ("wake", "answer") and engine.phase in ("INTRO", "PRACTICE", "STORY", "ACTIVE"):
                    if not engine.paused:
                        question_pause = getattr(engine, "pause_revision", 0) + 1
                        await engine.command("pause", {})
                    if question_pause is not None:
                        if pause_timeout is not None:
                            pause_timeout.cancel()
                        pause_timeout = asyncio.get_running_loop().call_later(
                            11 if stage == "wake" else 100,
                            lambda: asyncio.create_task(end_question_pause()),
                        )
                if stage in ("wake", "answer", "done"):
                    await ws.send_text(json.dumps({
                        "type": "mac_question_state", "stage": stage, "paused": engine.paused,
                    }))
            elif "listen_auto" in msg:         # hands-free "Hey H3" switch
                HANDS_FREE["on"] = bool(msg["listen_auto"])
                HANDS_FREE["robot_ok"] = None
                if engine.robot_connected:
                    await to_robot({"type": "listen_auto", "on": HANDS_FREE["on"]})
                await to_dashboard({"type": "listen_auto", "on": HANDS_FREE["on"],
                                    "robot": engine.robot_connected})
            elif "listen_arm" in msg:          # "Hey H3" button: robot mic takes the next sentence as the question
                if engine.robot_connected:
                    await to_robot({"type": "listen_arm"})
                else:
                    await ws.send_text(json.dumps({"type": "heard", "text": "",
                                                   "error": "Reachy is not connected, so there is no robot microphone."}))
            elif "listen" in msg:              # hold-to-talk Learn question on the robot mic
                if engine.robot_connected:
                    await to_robot({"type": "listen", "on": bool(msg["listen"])})
                elif msg["listen"]:
                    await ws.send_text(json.dumps({"type": "heard", "text": "",
                                                   "error": "Reachy is not connected, so there is no robot microphone."}))
    except WebSocketDisconnect:
        pass
    finally:
        dashboards.discard(ws)
        await end_question_pause()


@app.websocket("/ws/robot")
async def ws_robot(ws: WebSocket):
    await ws.accept()
    robots.add(ws)
    engine.robot_connected = True
    engine.robot_info = {"since": time.strftime("%H:%M:%S")}
    engine.log("robot", event="connected")
    # tell the robot where to look and what the current state is
    await ws.send_text(json.dumps({"type": "config", "robot": CFG["robot"],
                                   "metronome_bpm": CFG["challenges"]["cpr"]["metronome_bpm"]}))
    if HANDS_FREE["on"]:
        await ws.send_text(json.dumps({"type": "listen_auto", "on": True}))
    try:
        while True:
            msg = json.loads(await ws.receive_text())
            typ = msg.get("type")
            if typ == "hello":
                engine.robot_info.update({k: msg.get(k) for k in ("name", "sdk", "tts", "dry_run", "host")})
                engine.log("robot", event="hello", info=engine.robot_info)
            elif typ == "pong":
                rtt = (time.time() - float(msg.get("sent", time.time()))) * 1000
                engine.robot_info["rtt_ms"] = round(rtt, 1)
                await to_dashboard({"type": "pong", "rtt_ms": round(rtt, 1)})
            elif typ == "speech":
                if msg.get("id") == "education" and msg.get("duration") and engine.phase not in ("IDLE", "END"):
                    engine.question_asked(float(msg["duration"]) - float(msg.get("waited", 0)))
                # robot reports the real audio length; never cut the robot off mid-sentence
                if msg.get("id") != "education" and msg.get("duration") and engine.subtitle:
                    engine.speech_busy_until = max(engine.speech_busy_until,
                                                   engine.elapsed + float(msg["duration"]) - float(msg.get("waited", 0)))
            elif typ == "heard":                       # robot transcribed a spoken Learn question
                engine.log("robot", event="heard", text=msg.get("text", ""), error=msg.get("error"),
                           auto=bool(msg.get("auto")))
                await to_dashboard({k: msg.get(k) for k in ("type", "text", "error", "auto", "wake")})
                if msg.get("text"):
                    asyncio.create_task(answer_heard(msg["text"]))
            elif typ == "listen_log":                  # robot mic events -> dashboard Log tab
                engine.log("mic", source="robot", level=msg.get("level", "info"), msg=msg.get("msg", ""))
            elif typ == "listen_auto":                 # robot confirms hands-free on/off
                HANDS_FREE["robot_ok"] = bool(msg.get("on")) if HANDS_FREE["on"] else None
                await to_dashboard({"type": "listen_auto", "on": HANDS_FREE["on"] and bool(msg.get("on")),
                                    "robot": True, "mic_ok": bool(msg.get("on")) or not HANDS_FREE["on"]})
            elif typ == "error":
                engine.log("robot", event="error", error=msg.get("error"))
            elif typ == "sensor":                      # robot-side sensing (e.g. faces) if added later
                await engine.sensor(msg.get("evt", {}), source="robot")
    except WebSocketDisconnect:
        pass
    finally:
        robots.discard(ws)
        engine.robot_connected = bool(robots)
        HANDS_FREE["robot_ok"] = None
        engine.log("robot", event="disconnected")


@app.websocket("/ws/sensors")
async def ws_sensors(ws: WebSocket):
    await ws.accept()
    source = ws.query_params.get("source", "pi")
    engine.log("sensors", event="connected", source=source)
    try:
        while True:
            evt = json.loads(await ws.receive_text())
            await engine.sensor(evt, source=source)
    except WebSocketDisconnect:
        engine.log("sensors", event="disconnected", source=source)


def _lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def main() -> None:
    ap = argparse.ArgumentParser(description="Dr. H3-A1TH game server")
    ap.add_argument("--host", default=CFG["server"]["host"])
    ap.add_argument("--port", type=int, default=CFG["server"]["port"])
    args = ap.parse_args()
    print(f"\n  Dr. H3-A1TH dashboard:  http://{_lan_ip()}:{args.port}\n")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
