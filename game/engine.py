"""Deliberative layer: the Dr. H3-A1TH game, with every condition live at the same time.

Phases:  IDLE -> INTRO -> ACTIVE -> DEBRIEF -> END
Endings: win (all conditions treated), lose (health hits 0), timeup (session cap), rescue (operator)

There is no treatment order. From the moment ACTIVE starts, the patient has five problems at
once and every station's sensor events are scored. Each unresolved condition drains an equal
share of the health budget (game.health_model: nothing treated = 0 health at 2:30 of the 3:00
clock), less while the sensors show it being treated; treating one stops its drain and awards a
token and a health bonus exactly once.

The patient model (game.patient in config.json) adds the values no sensor measures, and the
snapshot marks them "simulated":
  * blood volume / blood lost: bleeding rate depends on the wound sensor (no pressure = full
    rate, partial = slower, sustained cover = stopped). Lost blood never comes back.
  * wound severity: rises while bleeding continues or the splinter is still in, falls while
    pressure is on and after the splinter is out.
  * vitals (HR, SpO2, BP) follow the health score.

The engine is transport-agnostic: the server passes in two async callbacks,
`to_robot(msg)` and `to_dashboard(msg)`, and feeds it sensor events and operator
commands. Everything is logged to logs/session_<timestamp>.jsonl.
"""

from __future__ import annotations

import asyncio
import json
import random
import time
from pathlib import Path
from typing import Awaitable, Callable

from . import scenarios as scen
from . import script
from .challenges import make_evaluators

Send = Callable[[dict], Awaitable[None]]

PLAY_PHASES = {"INTRO", "PRACTICE", "STORY", "ACTIVE"}


def spoken_time(seconds: float) -> str:
    """'about 2 minutes', 'about 1 minute', '40 seconds'."""
    if seconds >= 90:
        return f"about {round(seconds / 60)} minutes"
    if seconds >= 50:
        return "about 1 minute"
    return f"{max(10, int(round(seconds / 10)) * 10)} seconds"
# conditions that earn a token, in display order (not a treatment order)
CONDITIONS = ["cpr", "wound", "fluids", "epipen", "splinter"]


class GameEngine:
    def __init__(self, cfg: dict, to_robot: Send, to_dashboard: Send, log_dir: Path):
        self.cfg = cfg
        self.g = cfg["game"]
        self.pm = self.g.get("patient", {})
        self.to_robot = to_robot
        self.to_dashboard = to_dashboard
        self.log_dir = log_dir
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.logf = None
        self.evals = make_evaluators(cfg)
        self.robot_info: dict = {}
        self.robot_connected = False
        self.speech_output = cfg.get("speech", {}).get("output", "auto")
        self.sensor_mode = self.g.get("sensor_mode", "demo")   # demo | hardware
        self.sensor_sources: dict[str, float] = {}   # source -> last seen (time.time)
        self.station_seen: dict[str, float] = {}     # station -> last event (time.time)
        self.last_sensor: dict[str, dict] = {}       # station -> last event
        self.cpr_presses: list[float] = []           # recent press times (time.time) for the dashboard
        self.fluid_turn_t = 0.0                      # last knob turn (time.time) = "flow"
        self.story_cfg = self.g.get("story", {})     # story mode (game/scenarios.py)
        self._reset_state()

    # ------------------------------------------------------------------ state
    def _reset_state(self) -> None:
        self.phase = "IDLE"
        self.paused = False
        self.health = float(self.story_cfg.get("tutorial_start_health", 33)
                            if self.story_cfg.get("enabled") else self.g["start_health"])
        self.tokens = 0
        self.points = 0
        self.completed: list[str] = []
        self.badges: list[str] = []
        self.station: str | None = None   # focus: the condition the team touched last
        self.focus_t = -1e9
        self.players = int(self.g["default_players"])
        self.elapsed = 0.0           # session clock (pauses with the game)
        self.phase_t = 0.0
        self.last_progress = 0.0
        self.hint_level: dict[str, int] = {c: 0 for c in CONDITIONS}
        self.hints_given = 0
        self.briefed: set[str] = set()
        self.mistakes = 0
        self.mistakes_by: dict[str, int] = {c: 0 for c in CONDITIONS}
        self.last_mistake = -1e9
        self.mood = "calm"
        self.outcome: str | None = None
        self.speech_busy_until = 0.0  # session clock
        self.subtitle = ""
        self.say_queue: list[tuple[str, dict]] = []   # important lines that must not be dropped
        self.mark_done_count = 0
        self.station_times: dict[str, float] = {}
        self.metro_on = False
        # simulated patient
        p = self.pm
        self.blood_total = float(p.get("blood_total_ml", 1000))
        self.blood_lost = float(p.get("blood_lost_start_ml", 150))
        self._blood_acc = 0.0
        self.bleed_state = "none"      # none | partial | full  (pressure applied)
        self.severity = float(p.get("severity_start", 35))
        self.last_drain: dict[str, float] = {}
        # story mode: practice round, three patient stories, only their conditions live
        self.story_mode = bool(self.story_cfg.get("enabled", False))
        self.active: list[str] = list(CONDITIONS)    # conditions live this game
        self.scenarios: list[dict] = []
        self.game_t0: float | None = None            # session clock when ACTIVE started
        self.practice_i = -1
        self.practice_t = -1e9
        self.practice_done: set[str] = set()
        self.practice_touched: set[str] = set()
        self.practice_skipped: set[str] = set()
        self.practice_wait_t = -1e9
        self.wrong_tried: dict[str, float] = {}
        self.wrong_stations = 0
        self.question_until = -1e9                   # a student question is being answered
        self.question_time = False                   # story mode: open questions after the debrief
        self.questions_end = 0.0
        for e in self.evals.values():
            e.reset()

    @property
    def game_elapsed(self) -> float:
        """Game clock for the time cap. Story mode starts it at ACTIVE (practice and stories are free)."""
        if not self.story_mode:
            return self.elapsed
        return 0.0 if self.game_t0 is None else self.elapsed - self.game_t0

    @property
    def tutorial_seconds(self) -> float:
        return float(self.story_cfg.get("tutorial_seconds", 60))

    @property
    def game_seconds(self) -> float:
        """Story mode: the game clock (treatment + question time). Otherwise the whole session."""
        if self.story_mode:
            return float(self.story_cfg.get("game_seconds", 180))
        return float(self.g["max_session_seconds"])

    @property
    def max_seconds(self) -> float:
        """What the top-right clock counts down from right now (1:00 tutorial, then 3:00 game)."""
        if self.story_mode and self.phase in ("IDLE", "INTRO", "PRACTICE"):
            return self.tutorial_seconds
        return self.game_seconds

    @property
    def time_left(self) -> float:
        if self.story_mode and self.phase in ("IDLE", "INTRO"):
            return self.tutorial_seconds
        if self.story_mode and self.phase == "PRACTICE":
            return max(0.0, self.tutorial_seconds - (self.elapsed - self.phase_t))
        if self.question_time:                  # question window after the debrief
            return max(0.0, self.questions_end - self.elapsed)
        return max(0.0, self.game_seconds - self.game_elapsed)

    def speaker(self) -> str:
        """Who voices the lines: robot, dashboard or both."""
        if self.speech_output in ("robot", "dashboard", "both"):
            return self.speech_output
        if self.robot_connected and self.robot_info.get("tts") not in (None, "none"):
            return "robot"
        return "dashboard"

    def resolved(self, c: str) -> bool:
        return c in self.completed

    def needs(self, c: str) -> bool:
        """Live this game and not treated yet."""
        return c in self.active and c not in self.completed

    # ------------------------------------------------------------------ logging
    def log(self, kind: str, **data) -> None:
        rec = {"t": round(time.time(), 3), "clock": round(self.elapsed, 2), "phase": self.phase,
               "kind": kind, **data}
        if self.logf:
            self.logf.write(json.dumps(rec) + "\n")
            self.logf.flush()
        asyncio.get_event_loop().create_task(self.to_dashboard({"type": "log", "entry": rec}))

    # ------------------------------------------------------------------ outputs
    async def say(self, line_id: str, **fmt) -> None:
        line = script.render(line_id, **fmt)
        words = len(line["text"].split())
        dur = 0.6 + words / self.g["words_per_second"] if words else 0.0
        msg = {"type": "say", **line, "duration": round(dur, 2), "speaker": self.speaker()}
        if words:
            self.speech_busy_until = self.elapsed + dur
            self.subtitle = line["text"]
        self.log("say", id=line_id, text=line["text"], duration=round(dur, 2))
        await self.to_robot(msg)
        await self.to_dashboard(msg)

    async def say_soon(self, line_id: str, **fmt) -> None:
        """Important line (success, brief): say now, or as soon as the robot is free."""
        if not self.speaking() and not self.say_queue:
            await self.say(line_id, **fmt)
        elif len(self.say_queue) < 10:
            self.say_queue.append((line_id, fmt))

    async def gesture(self, name: str, **kw) -> None:
        msg = {"type": "gesture", "name": name, **kw}
        await self.to_robot(msg)
        await self.to_dashboard(msg)

    def speaking(self) -> bool:
        return self.elapsed < self.speech_busy_until

    async def _metronome(self, on: bool) -> None:
        if on != self.metro_on:
            self.metro_on = on
            await self.to_robot({"type": "metronome", "on": on,
                                 "bpm": self.cfg["challenges"]["cpr"]["metronome_bpm"]})

    # ------------------------------------------------------------------ operator
    async def command(self, cmd: str, args: dict) -> None:
        if cmd in ("start", "reset", "stop", "pause", "resume", "toggle_pause"):
            self.pause_revision = getattr(self, "pause_revision", 0) + 1
        self.log("operator", cmd=cmd, args=args)
        if cmd == "start":
            await self.start(int(args.get("players", self.players)))
        elif cmd == "pause" and self.phase in PLAY_PHASES:
            self.paused = True
            await self._metronome(False)
            await self.to_robot({"type": "pause", "on": True})
        elif cmd == "resume":
            self.paused = False
            await self.to_robot({"type": "pause", "on": False})
        elif cmd == "toggle_pause":
            await self.command("resume" if self.paused else "pause", {})
        elif cmd == "mark_done" and self.phase == "ACTIVE":
            c = args.get("station") or self.station or next((x for x in self.active if not self.resolved(x)), None)
            if c not in self.active:
                c = next((x for x in self.active if not self.resolved(x)), None)
            if c in self.active and not self.resolved(c):
                self.mark_done_count += 1
                self.evals[c].done = True
                await self._success(c, by_operator=True)
        elif cmd == "epipen_administer":     # WoZ: operator holds while the pen is in the dummy
            await self.sensor({"station": "epipen", "type": "administer", "on": bool(args.get("on"))},
                              source="operator")
        elif cmd == "splinter_removed":      # WoZ: operator confirms the splinter is out
            await self.sensor({"station": "splinter", "type": "removed"}, source="operator")
        elif cmd == "rescue" and self.phase in PLAY_PHASES | {"DEBRIEF", "END"}:
            await self._end("rescue")
        elif cmd == "reset":
            self._reset_state()
            await self.to_robot({"type": "reset"})
        elif cmd == "sensor_mode":
            self.sensor_mode = "hardware" if args.get("value") == "hardware" else "demo"
            self.log("sensor_mode", mode=self.sensor_mode)
        elif cmd == "hint" and self.phase == "ACTIVE":
            await self._give_hint(force=True)
        elif cmd == "speech_output":
            self.speech_output = args.get("value", "auto")
        elif cmd == "adjust_health":        # testing robot reactions to health
            await self._change_health(float(args.get("delta", 0)), reason="operator test")
        elif cmd == "set_health":
            await self._change_health(float(args.get("value", 60)) - self.health, reason="operator test")
        elif cmd == "robot_gesture":
            await self.gesture(args.get("name", "nod"), gaze=args.get("gaze"))
        elif cmd == "robot_look":
            await self.to_robot({"type": "gaze", "target": args.get("target", "players")})
        elif cmd == "robot_say":
            await self.say(args.get("line", "test"))
        elif cmd == "robot_metronome":
            await self.to_robot({"type": "metronome", "on": bool(args.get("on")),
                                 "bpm": self.cfg["challenges"]["cpr"]["metronome_bpm"]})
        elif cmd == "test_questions" and self.story_mode:
            await self._jump_to_questions()
        elif cmd == "ping":
            await self.to_robot({"type": "ping", "sent": time.time()})
        elif cmd in ("skip_to", "focus") and self.phase == "ACTIVE":
            c = args.get("station", "cpr")
            if c in CONDITIONS:            # no order any more: just point the robot at it
                await self._set_focus(c, force=True)

    async def start(self, players: int) -> None:
        self._reset_state()
        self.players = max(1, min(4, players))
        stamp = time.strftime("%Y%m%d_%H%M%S")
        if self.logf:
            self.logf.close()
        self.logf = open(self.log_dir / f"session_{stamp}.jsonl", "w")
        self.log("session_start", players=self.players, config=self.g)
        if self.story_mode:                 # tutorial: a weak patient whose health slowly drops
            self.health = float(self.story_cfg.get("tutorial_start_health", 33))
        await self._set_phase("INTRO")
        await self.to_robot({"type": "start"})
        await self.say("intro_story" if self.story_mode else "intro")

    # ------------------------------------------------------------------ sensors
    async def sensor(self, evt: dict, source: str = "virtual") -> None:
        st = evt.get("station")
        if source == "virtual" and self.sensor_mode == "hardware":
            return                                    # hardware mode: no simulated sensor changes
        self.sensor_sources[source] = time.time()     # heartbeats count as "connected"
        if st not in self.evals:
            return
        self.station_seen[st] = time.time()
        self.last_sensor[st] = evt
        ev = self.evals[st]
        # live readouts always follow the sensors (setup, calibration, dashboard)
        ev.observe(evt)
        if st == "cpr" and evt.get("type") == "press":
            self.cpr_presses = [t for t in self.cpr_presses if time.time() - t < 10] + [time.time()]
        if st == "fluids" and evt.get("type") in ("turn", "position", "level"):
            self.fluid_turn_t = time.time()
        if self.paused:
            return
        if self.phase == "PRACTICE":
            return await self._practice_event(st, evt)
        if self.phase == "ACTIVE" and st not in self.active:
            if self._meaningful(st, evt):
                await self._wrong_station(st)
            return
        if self.phase != "ACTIVE" or ev.done:
            return                                    # shown, but not scored
        if evt.get("type") != "reading" and evt.get("type") != "imu":
            self.log("sensor", source=source, evt=evt)
        await self._apply(st, ev.on_event(evt, time.monotonic()))

    async def _apply(self, st: str, actions: list[dict]) -> None:
        for a in actions:
            k = a["kind"]
            if k == "progress":
                self.last_progress = self.elapsed
                await self._set_focus(st)
            elif k == "say":
                if not self.speaking() and not self.say_queue:   # never talk over ourselves
                    await self.say(a["line"])
            elif k == "cue":
                await self.to_robot({"type": "cue", "name": a["name"]})
                await self.to_dashboard({"type": "cue", "name": a["name"]})
            elif k == "mistake":
                if self.elapsed - self.last_mistake >= self.g["mistake_cooldown_seconds"]:
                    self.last_mistake = self.elapsed
                    self.mistakes += 1
                    self.mistakes_by[st] = self.mistakes_by.get(st, 0) + 1
                    await self._change_health(-self.g["mistake_penalty"], reason=a.get("reason", "mistake"))
            elif k == "success":
                await self._success(st)

    async def _set_focus(self, st: str, force: bool = False) -> None:
        """The robot looks at (and the dashboard highlights) the condition being worked on."""
        first = st not in self.briefed
        if st != self.station and (force or self.elapsed - self.focus_t >= 2.0):
            self.station = st
            self.focus_t = self.elapsed
            await self.to_robot({"type": "gaze", "target": st})
        if first and not self.resolved(st):
            self.briefed.add(st)
            await self.say_soon((f"right_{st}" if self.story_mode and st in self.active else st + "_brief"))

    # ------------------------------------------------------------------ health
    async def _change_health(self, delta: float, reason: str) -> None:
        before = self.health
        self.health = max(0.0, min(float(self.g["max_health"]), self.health + delta))
        msg = {"type": "health_delta", "delta": round(self.health - before, 1),
               "health": round(self.health, 1), "reason": reason}
        self.log("health", **msg)
        await self.to_robot(msg)
        await self.to_dashboard(msg)
        await self._check_mood()

    def _mood_for(self, h: float) -> str:
        th = self.g["mood_thresholds"]
        if h < th["urgent"]:
            return "urgent"
        if h < th["concerned"]:
            return "concerned"
        return "calm"

    async def _check_mood(self) -> None:
        m = self._mood_for(self.health)
        if m == self.mood:
            return
        worse = ["calm", "concerned", "urgent"].index(m) > ["calm", "concerned", "urgent"].index(self.mood)
        self.mood = m
        self.log("mood", mood=m)
        await self.to_robot({"type": "mood", "mood": m, "health": round(self.health, 1)})
        await self.to_dashboard({"type": "mood", "mood": m})
        if worse and self.phase == "ACTIVE" and not self.speaking():
            await self.say("mood_" + m)

    # ------------------------------------------------------------------ simulated patient
    def bleeding_rate(self) -> float:
        """mL per second of blood loss right now (0 once the bleeding is controlled)."""
        if not self.needs("wound"):
            return 0.0
        p = self.pm
        return float({"full": p.get("bleed_ml_s_pressed", 0.8),
                      "partial": p.get("bleed_ml_s_partial", 2.5)}.get(self.bleed_state,
                                                                       p.get("bleed_ml_s", 5.0)))

    def _update_pressure_state(self) -> None:
        """none / partial / full pressure from the wound sensor, with hysteresis."""
        w = self.evals["wound"]
        p = self.pm
        part = float(p.get("pressure_partial_prox", 150))
        band = float(p.get("pressure_hysteresis_prox", 25))
        if w.covered:
            self.bleed_state = "full"
        elif w.prox >= part + (0 if self.bleed_state == "none" else -band):
            self.bleed_state = "partial"
        else:
            self.bleed_state = "none"

    def pressure_pct(self) -> int:
        w = self.evals["wound"]
        full = float(self.pm.get("pressure_full_scale_prox", 600))
        return int(max(0.0, min(100.0, w.prox / full * 100)))

    def drain_share(self) -> float:
        """Health per second ONE untreated condition costs (game.health_model).

        The health budget is tied to the clock: if the team treats nothing, the live conditions
        together take health from 100 to 0 in lose_after_seconds (2:30 of the 3:00 game), so a
        team that does nothing loses before time runs out. Each condition is an equal share."""
        hm = self.g.get("health_model", {})
        n = max(1, len(self.active))
        return float(self.g["max_health"]) / (float(hm.get("lose_after_seconds", 150)) * n)

    def treating(self, c: str) -> float:
        """How much of its share an untreated condition still drains (1 = untouched, 0 = none),
        from the live sensor readings: working on a station slows the damage before it is done."""
        hm = self.g.get("health_model", {}).get("while_treating", {})
        ev = self.evals[c]
        if c == "cpr":           # good-pace compressions in the last 2 s keep blood moving
            ch = self.cfg["challenges"]["cpr"]
            lo, hi = 60.0 / ch["good_interval_max_s"], 60.0 / ch["good_interval_min_s"]
            pumping = bool(self.cpr_presses) and time.time() - self.cpr_presses[-1] < 2.0
            return float(hm.get("cpr_good_pace", 0.3)) if pumping and lo <= ev.bpm <= hi else 1.0
        if c == "wound":         # pressure slows the bleeding: drain follows the bleed rate
            full = float(self.pm.get("bleed_ml_s", 5.0)) or 1.0
            return max(0.0, min(1.0, self.bleeding_rate() / full))
        if c == "fluids":        # the bag refills toward the green zone: drain falls to 0 at MIN
            f = self.cfg["challenges"]["fluids"]
            if ev.level > f["green_max"]:
                return float(hm.get("fluids_overfilled", 0.5))
            span = max(1.0, f["green_min"] - f["start_level"])
            return max(0.0, min(1.0, (f["green_min"] - ev.level) / span))
        if c == "epipen":        # pen held straight in the thigh: the dose is going in
            return float(hm.get("epipen_holding", 0.3)) if getattr(ev, "straight_since", None) else 1.0
        return 1.0               # splinter: hurts until it is out

    def drains(self) -> dict[str, float]:
        """Health lost per second from each unresolved condition (see drain_share / treating)."""
        share = self.drain_share()
        out = {c: share * self.treating(c) for c in self.active if self.needs(c)}
        return {k: v for k, v in out.items() if v > 0}

    def _simulate(self, dt: float) -> None:
        p = self.pm
        self._update_pressure_state()
        # blood: lost in visible, discrete steps; never comes back
        step = float(p.get("blood_step_ml", 20))
        self._blood_acc += self.bleeding_rate() * dt
        while self._blood_acc >= step:
            self._blood_acc -= step
            self.blood_lost = min(self.blood_total, self.blood_lost + step)
        # wound severity (simulated; rules from config)
        s = self.severity
        if self.needs("wound"):
            s += p.get("severity_up_bleeding_per_s", 0.35) * dt
        if self.needs("splinter"):
            s += p.get("severity_up_splinter_per_s", 0.15) * dt
        if self.bleed_state in ("partial", "full"):
            s -= p.get("severity_down_pressure_per_s", 1.2) * dt
        if not self.needs("wound") and not self.needs("splinter"):
            s -= p.get("severity_down_treated_per_s", 0.6) * dt
        self.severity = max(0.0, min(100.0, s))

    # ------------------------------------------------------------------ phases
    async def _set_phase(self, phase: str) -> None:
        self.phase = phase
        self.phase_t = self.elapsed
        self.log("phase", to=phase, station=self.station)
        await self.to_robot({"type": "phase", "phase": phase, "station": self.station})

    async def _success(self, st: str, by_operator: bool = False) -> None:
        if self.resolved(st):
            return                                     # rewards exactly once per condition
        self.completed.append(st)
        self.tokens += 1
        r = self.g.get("rewards", {})
        self.points += int(r.get("points_per_token", 100))
        self.station_times[st] = round(self.elapsed - self.phase_t, 1)
        if st == "cpr":
            await self._metronome(False)
        if st == "splinter":
            self.severity = max(0.0, self.severity - self.pm.get("severity_drop_on_splinter", 15))
        self.log("success", station=st, seconds=self.station_times[st], by_operator=by_operator)
        await self._change_health(self.g["success_bonus"], reason=f"{st} complete")
        await self._award_badges(st)
        await self.to_robot({"type": "sfx", "name": "success"})
        await self.to_dashboard({"type": "achievement", "station": st, "tokens": self.tokens,
                                 "points": self.points})
        await self.say_soon(st + "_success")

    async def _award_badges(self, st: str) -> None:
        r = self.g.get("rewards", {})
        new = []
        if self.tokens == 1:
            new.append("first_response")
        if st == "epipen" and self.mistakes_by.get("epipen", 0) == 0:
            new.append("steady_hands")
        if st == "cpr" and self.mistakes_by.get("cpr", 0) == 0:
            new.append("perfect_rhythm")
        if st == "splinter" and self.mistakes_by.get("splinter", 0) == 0:
            new.append("gentle_touch")
        for b in new:
            if b not in self.badges:
                self.badges.append(b)
                self.points += int(r.get("points_per_badge", 50))
                self.log("badge", badge=b)
                await self.to_dashboard({"type": "badge", "badge": b})

    async def _end(self, outcome: str) -> None:
        await self._metronome(False)
        self.say_queue.clear()
        self.outcome = outcome
        await self._set_phase("DEBRIEF")
        self.log("outcome", outcome=outcome, tokens=self.tokens, health=round(self.health, 1),
                 mistakes=self.mistakes, station_times=self.station_times,
                 blood_lost=round(self.blood_lost), severity=round(self.severity, 1))
        await self.to_robot({"type": "outcome", "outcome": outcome})
        if self.story_mode and self.scenarios:
            await self.say(outcome + "_story", tokens=self.tokens, total=len(self.active))
            for sc in self.scenarios:        # one short biology explanation per patient
                self.say_queue.append((f"explain_{sc['id']}",
                                       {"verdict": scen.verdict(sc, self.resolved(sc["station"]))}))
            self.say_queue.append(("debrief_close", {}))
            self.say_queue.append(("questions_open", {}))
        else:
            await self.say(outcome, tokens=self.tokens)

    async def _give_hint(self, force: bool = False) -> None:
        """Hint for the most urgent unresolved condition (the one draining the most health)."""
        drains = self.drains()
        open_ = [c for c in self.active if not self.resolved(c)]
        if not open_:
            return
        def urgency(x):
            return drains.get(x, 0)
        # most urgent first, but move on to other conditions once one has had all its hints
        fresh = [x for x in open_ if self.hint_level.get(x, 0) < 3] or open_
        c = max(fresh, key=lambda x: (urgency(x), -self.hint_level.get(x, 0)))
        lvl = min(3, self.hint_level.get(c, 0) + 1)
        self.hint_level[c] = lvl
        self.hints_given += 1
        self.last_progress = self.elapsed
        self.log("hint", level=lvl, station=c, forced=force)
        await self.to_robot({"type": "gaze", "target": c})
        line = f"{c}_hint{lvl}"
        sc = next((x for x in self.scenarios if x["station"] == c), None)
        if self.story_mode and sc and lvl == 1:
            line = f"clue_{sc['id']}"       # first hint points back at the symptoms
        if force:
            self.say_queue.clear()
            await self.say(line)
        else:
            await self.say_soon(line)

    # ------------------------------------------------------------------ main loop
    async def run(self) -> None:
        last = time.monotonic()
        last_push = 0.0
        while True:
            await asyncio.sleep(0.1)
            now = time.monotonic()
            dt, last = now - last, now
            try:
                await self._tick(dt)
            except Exception as exc:  # keep the game alive no matter what
                self.log("error", error=repr(exc))
            if now - last_push >= 0.2:
                last_push = now
                await self.to_dashboard(self.snapshot())
                await self.to_robot({"type": "state", "health": round(self.health, 1), "mood": self.mood,
                                     "phase": self.phase, "station": self.station,
                                     "time_left": round(self.time_left, 1), "paused": self.paused})

    async def _tick(self, dt: float) -> None:
        if self.phase in ("IDLE", "END") or self.paused:
            return
        self.elapsed += dt

        if self.phase == "PRACTICE" and self.story_mode:   # tutorial health goes down, but never to a loss
            floor = float(self.story_cfg.get("tutorial_min_health", 5))
            if self.health > floor:
                self.health = max(floor, self.health - float(self.story_cfg.get("tutorial_drain_per_s", 0.33)) * dt)

        if self.phase == "ACTIVE":
            self._simulate(dt)
            before_mood = self.mood
            if self.elapsed >= self.question_until:      # no health loss while a question is answered
                self.health = max(0.0, self.health - sum(self.drains().values()) * dt)
            if self._mood_for(self.health) != before_mood:
                await self._check_mood()

        # endings (checked in priority order)
        if self.phase in PLAY_PHASES:
            if self.health <= 0:
                return await self._end("lose")
            reserve = 0 if self.story_mode else self.g["debrief_reserve_seconds"]
            if self.game_elapsed >= self.game_seconds - reserve:
                return await self._end("timeup")

        if self.phase == "INTRO" and not self.speaking():
            if self.story_mode:
                await self._start_practice()
            else:
                await self._set_phase("ACTIVE")
                self.last_progress = self.elapsed
        elif self.phase == "PRACTICE":
            await self._practice_tick()
        elif self.phase == "STORY":
            if self.say_queue and not self.speaking():
                line, fmt = self.say_queue.pop(0)
                await self.say(line, **fmt)
            elif not self.say_queue and not self.speaking():
                await self._start_active()
        elif self.phase == "ACTIVE":
            if all(not self.needs(c) for c in CONDITIONS) and not self.speaking() and not self.say_queue:
                return await self._end("win")
            for c in self.active:
                if not self.evals[c].done:
                    await self._apply(c, self.evals[c].tick(time.monotonic()))
            # CPR metronome on the robot while the team is doing compressions
            recent = self.cpr_presses and time.time() - self.cpr_presses[-1] < 2.5
            await self._metronome(bool(recent) and self.needs("cpr"))
            if self.say_queue and not self.speaking():
                line, fmt = self.say_queue.pop(0)
                await self.say(line, **fmt)
            hints = self.g["hint_after_seconds"]
            idle = self.elapsed - self.last_progress
            if idle >= hints[min(self.hints_given, len(hints) - 1)] and not self.speaking() \
                    and not self.say_queue:
                await self._give_hint()
        elif self.phase == "DEBRIEF" and self.say_queue and not self.speaking():
            line, fmt = self.say_queue.pop(0)      # story mode: scenario explanations
            if line == "questions_open":           # always offered: at least questions_min_seconds
                window = max(self.time_left, float(self.story_cfg.get("questions_min_seconds", 60)))
                self.questions_end = self.elapsed + window
                self.question_time = True
                fmt = {**fmt, "left": spoken_time(window)}
            await self.say(line, **fmt)
        elif self.phase == "DEBRIEF" and self.question_time and not self.speaking():
            if self.time_left <= 0:                # question time is over
                self.question_time = False
                await self.say("questions_close")
        elif self.phase == "DEBRIEF" and not self.speaking():
            await self._set_phase("END")
            self.log("session_end", elapsed=round(self.elapsed, 1))
            await self.to_robot({"type": "end", "outcome": self.outcome})

    # ------------------------------------------------------------------ story mode
    def practice_station(self) -> str | None:
        return CONDITIONS[self.practice_i] if 0 <= self.practice_i < len(CONDITIONS) else None

    async def _start_practice(self) -> None:
        for e in self.evals.values():
            e.reset()
        self.practice_i, self.practice_t = -1, None
        self.practice_done, self.practice_touched, self.practice_skipped = set(), set(), set()
        await self._set_phase("PRACTICE")

    async def _practice_event(self, st: str, evt: dict) -> None:
        """Practice: the station being taught is scored with feedback, but no health change.
        Using another station gets a short "wait for it" so the team always hears a response."""
        ev = self.evals[st]
        cur = self.practice_station()
        if st != cur:
            if self._meaningful(st, evt) and cur and self.elapsed - self.practice_wait_t > 6 \
                    and not self.speaking() and st not in self.practice_done:
                self.practice_wait_t = self.elapsed
                await self.say("practice_wait", station=script.STATION_NAMES[cur])
            return
        if ev.done:
            return
        if st not in self.practice_touched and self._meaningful(st, evt):
            self.practice_touched.add(st)
            self.log("practice_try", station=st)
            if not self.speaking():
                await self.say(f"practice_ack_{st}")
        acts = ev.on_event(evt, time.monotonic())
        # CPR practice: a few good compressions are enough (the game needs the full count)
        if st == "cpr" and ev.good >= int(self.story_cfg.get("practice_cpr_good", 6)):
            ev.done = True
            acts.append({"kind": "success"})
        await self._practice_apply(st, acts)

    async def _practice_apply(self, st: str, actions: list[dict]) -> None:
        for a in actions:
            k = a["kind"]
            if k == "say" and not self.speaking() and not self.say_queue:
                await self.say(a["line"])
            elif k == "cue":
                await self.to_robot({"type": "cue", "name": a["name"]})
                await self.to_dashboard({"type": "cue", "name": a["name"]})
            elif k == "success" and st not in self.practice_done:
                self.practice_done.add(st)
                self.log("practice_done", station=st)
                await self.to_robot({"type": "sfx", "name": "success"})
                await self.to_dashboard({"type": "achievement", "station": st, "practice": True})
                self.say_queue.clear()
                line = f"practice_good{(len(self.practice_done) - 1) % len(scen.NICELY_DONE)}"
                if self.speaking():
                    self.say_queue.append((line, {}))
                else:
                    await self.say(line)

    def practice_left(self) -> float | None:
        """Seconds left to try the current practice station (None while Reachy explains it)."""
        if self.practice_t is None:
            return None
        return max(0.0, float(self.story_cfg.get("practice_try_seconds", 8)) - (self.elapsed - self.practice_t))

    async def _practice_tick(self) -> None:
        st = self.practice_station()
        if st and not self.evals[st].done:
            await self._practice_apply(st, self.evals[st].tick(time.monotonic()))
        recent = self.cpr_presses and time.time() - self.cpr_presses[-1] < 2.5
        await self._metronome(bool(recent) and st == "cpr" and "cpr" not in self.practice_done)
        if self.say_queue and not self.speaking():
            line, fmt = self.say_queue.pop(0)
            return await self.say(line, **fmt)
        if self.speaking() or self.say_queue:
            return
        over = self.elapsed - self.phase_t >= self.tutorial_seconds
        if st is not None and not over:
            if self.practice_t is None:          # instruction finished: the team's turn starts now
                self.practice_t = self.elapsed
                return
            if st not in self.practice_done:
                if self.practice_left() > 0:
                    return
                if st not in self.practice_skipped:   # no "good try" filler: the 1:00 tutorial is tight
                    self.practice_skipped.add(st)
                    self.log("practice_skip", station=st)
        # next station
        self.practice_i += 1
        nxt = self.practice_station()
        if nxt is None or over:
            await self._metronome(False)
            return await self._start_story()
        self.practice_t = None
        await self.to_robot({"type": "gaze", "target": nxt})
        await self.to_dashboard({"type": "practice", "station": nxt})
        await self.say(f"practice_{nxt}")

    async def _start_story(self) -> None:
        c = self.story_cfg
        self.scenarios = scen.pick(CONDITIONS, int(c.get("conditions_per_game", 3)),
                                   c.get("fixed_scenarios") or None, random.Random())
        self.active = [s["station"] for s in self.scenarios]
        self.health = float(self.g["max_health"])   # the real game starts at 100%
        self.log("scenarios", ids=[s["id"] for s in self.scenarios], active=self.active)
        await self._set_phase("STORY")
        self.say_queue.clear()
        await self.say("practice_end")
        self.say_queue.append(("story_intro", {}))
        for i, s in enumerate(self.scenarios):
            lead = scen.LEADS[i] if i < len(self.scenarios) - 1 else "Finally,"
            self.say_queue.append((f"story_{s['id']}", {"lead": lead}))
        self.say_queue.append(("story_go", {}))

    async def _jump_to_questions(self) -> None:
        """Operator test: skip the game and go straight to the ending's question time
        ("Good job today, doctors!" + "Do you have any general science questions?")."""
        self._reset_state()
        self.scenarios = scen.pick(CONDITIONS, int(self.story_cfg.get("conditions_per_game", 3)),
                                   self.story_cfg.get("fixed_scenarios") or None, random.Random())
        self.active = [s["station"] for s in self.scenarios]
        self.completed = list(self.active)
        self.tokens = len(self.active)
        self.health = float(self.g["max_health"])
        self.game_t0 = self.elapsed - self.game_seconds          # game clock used up
        self.outcome = "win"
        self.log("test_questions", scenarios=[s["id"] for s in self.scenarios])
        await self._set_phase("DEBRIEF")
        await self.to_robot({"type": "outcome", "outcome": "win"})
        self.say_queue = [("debrief_close", {}), ("questions_open", {})]

    def story_context(self) -> dict | None:
        """Alex's story as it stands right now, for answering students' questions mid-game:
        {"text": prompt text, "todo": untreated scenarios (most urgent first), "done": treated ones}."""
        if not (self.story_mode and self.scenarios and self.phase in ("STORY", "ACTIVE", "DEBRIEF")):
            return None
        lines = [f"Patient: {scen.PATIENT}, age 13, has {len(self.scenarios)} problems at once "
                 f"(game phase: {self.phase}{', paused' if self.paused else ''})."]
        urgency = ["cpr", "epipen", "wound", "fluids", "splinter"]      # most life-threatening first
        ordered = sorted(self.scenarios, key=lambda s: (s["station"] in self.completed,
                                                        urgency.index(s["station"]) if s["station"] in urgency else 9))
        todo = [s for s in ordered if s["station"] not in self.completed]
        for i, s in enumerate(ordered, 1):
            done = s["station"] in self.completed
            lines.append(f"Problem {i}: {s['event']}")
            if done:
                lines.append(f"  Status: TREATED (it was {s['problem']}). Explanation you may share: {s['explain']}")
            else:
                lines.append(f"  Status: STILL NEEDS TREATMENT. Hint you may give: {s['clue']}")
        if self.wrong_stations:
            lines.append("Stations the team tried that Alex does not need: " + ", ".join(self.wrong_stations) + ".")
        return {"text": "\n".join(lines), "todo": todo,
                "done": [s for s in ordered if s["station"] in self.completed]}

    async def _start_active(self) -> None:
        for e in self.evals.values():
            e.reset()                       # practice progress does not count
        self.cpr_presses = []
        if not self.needs("wound") and not self.needs("splinter"):
            self.severity = 0.0             # no wound in this game
        self.game_t0 = self.elapsed
        await self._set_phase("ACTIVE")
        self.last_progress = self.elapsed

    def _meaningful(self, st: str, evt: dict) -> bool:
        """A real attempt at a station (not a background sensor reading)."""
        typ = evt.get("type")
        return {"cpr": typ == "press",
                "wound": typ == "reading" and self.evals["wound"].covered,
                "fluids": typ in ("turn", "position", "level"),
                "epipen": typ == "administer" and bool(evt.get("on")),
                "splinter": typ == "removed" or (typ == "touch" and evt.get("pad") == "edge"),
                }.get(st, False)

    async def _wrong_station(self, st: str) -> None:
        """The team used a station no patient needs: explain once (with a penalty), then remind."""
        last = self.wrong_tried.get(st)
        if last is not None and self.elapsed - last < float(self.story_cfg.get("wrong_station_cooldown_s", 8)):
            return
        self.wrong_tried[st] = self.elapsed
        self.last_progress = self.elapsed
        self.wrong_stations += 1
        self.log("wrong_station", station=st, first=last is None)
        await self.to_dashboard({"type": "wrong_station", "station": st})
        await self.to_robot({"type": "gaze", "target": st})
        if last is None:
            self.mistakes += 1
            self.mistakes_by[st] = self.mistakes_by.get(st, 0) + 1
            if self.speaking():
                self.say_queue.insert(0, (f"wrong_{st}", {}))   # right after the current line
            else:
                await self.say(f"wrong_{st}")                   # before any health-mood line
            await self._change_health(-float(self.story_cfg.get("wrong_station_penalty", 3)),
                                      reason=f"wrong station: {st}")
        elif not self.speaking():
            await self.say("wrong_again")

    def question_asked(self, seconds: float) -> None:
        """A student question is being answered: the robot is busy, hints wait, health holds."""
        until = self.elapsed + seconds
        self.speech_busy_until = max(self.speech_busy_until, until)
        if self.story_cfg.get("pause_drain_during_answer", True):
            self.question_until = until
        self.last_progress = max(self.last_progress, until)
        self.log("question", seconds=round(seconds, 1))

    # ------------------------------------------------------------------ snapshot
    def snapshot(self) -> dict:
        h = self.health
        now = time.time()
        # simulated vitals that follow the health score (no vital-sign sensors exist)
        hr = 0 if h <= 0 else round(150 - h * 0.7)
        spo2 = 0 if h <= 0 else round(80 + h * 0.19)
        sys_bp = 0 if h <= 0 else round(70 + h * 0.5)
        r = self.g.get("rewards", {})
        fl = self.evals["fluids"]
        return {
            "type": "snapshot",
            "phase": self.phase, "paused": self.paused, "health": round(h, 1),
            "tokens": self.tokens, "completed": self.completed, "conditions": self.active,
            "order": self.active,
            "story": {"enabled": self.story_mode,
                      "practice_station": self.practice_station() if self.phase == "PRACTICE" else None,
                      "practice_left": (round(self.practice_left(), 1) if self.practice_left() is not None
                                        else None) if self.phase == "PRACTICE" else None,
                      "practice_done": sorted(self.practice_done),
                      "patient": scen.PATIENT,
                      "scenarios": [{"id": x["id"], "problem": x["problem"], "station": x["station"],
                                     "story": x["event"], "standard": x["standard"]}
                                    for x in self.scenarios],
                      "wrong_stations": self.wrong_stations}, "station": self.station, "role": None,
            "players": self.players, "elapsed": round(self.elapsed, 1),
            "time_left": round(self.time_left, 1), "max_seconds": self.max_seconds,
            "question_time": self.question_time,
            "hint_level": max(self.hint_level.values()), "hints": self.hint_level,
            "mistakes": self.mistakes, "mood": self.mood,
            "outcome": self.outcome, "subtitle": self.subtitle, "speaking": self.speaking(),
            "points": self.points, "badges": self.badges,
            "level": 1 + self.points // int(r.get("points_per_level", 400)),
            "points_per_level": int(r.get("points_per_level", 400)),
            "vitals": {"hr": hr, "spo2": spo2, "bp": f"{sys_bp}/{max(0, sys_bp - 40)}", "simulated": True},
            "patient": {
                "drains": {k: round(v, 3) for k, v in self.drains().items()} if self.phase == "ACTIVE" else {},
                "blood_total": round(self.blood_total), "blood_lost": round(self.blood_lost),
                "blood_remaining": round(self.blood_total - self.blood_lost),
                "bleed_rate": round(self.bleeding_rate(), 2), "bleed_state": self.bleed_state,
                "pressure_pct": self.pressure_pct(), "bleeding_controlled": self.resolved("wound"),
                "severity": round(self.severity, 1), "splinter_present": self.needs("splinter"),
                "fluid_level": round(fl.level, 1), "fluid_min": self.pm.get("fluid_min_level", 40),
                "fluid_flow": now - self.fluid_turn_t < 1.5,
                "cpr_presses_ago": [round(now - t, 2) for t in self.cpr_presses[-12:]],
            },
            "station_display": {k: e.display() for k, e in self.evals.items()},
            "sensor_mode": self.sensor_mode,
            "station_age": {k: round(now - v, 1) for k, v in self.station_seen.items()},
            "robot": {"connected": self.robot_connected, **self.robot_info},
            "speaker": self.speaker(), "speech_output": self.speech_output,
            "sensor_sources": {k: round(now - v, 1) for k, v in self.sensor_sources.items()},
        }
