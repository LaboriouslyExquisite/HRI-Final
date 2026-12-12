"""Reactive layer: one evaluator per station.

Each evaluator turns raw sensor events (from the Raspberry Pi 5 sensor node or the
dashboard's Virtual Sensors tab; both send the same JSON) into task decisions.

Sensor event formats (all JSON, field "station" picks the evaluator):
  CPR       {"station":"cpr","type":"press"}                        (Qwiic button)
  Wound     {"station":"wound","type":"reading","prox":850,"covered":true} (VCNL4040 distance;
            "covered" is decided on the Pi from its calibration, else prox >= prox_covered_above)
  Fluids    {"station":"fluids","type":"turn","delta":1}            (rotary encoder steps)
            {"station":"fluids","type":"position","value":42}       (absolute encoder position)
  EpiPen    {"station":"epipen","type":"imu","angle_deg":8,"gyro_dps":5}  (IMU tilt from vertical)
            {"station":"epipen","type":"administer","on":true|false} (dashboard hold button: the
                                                        operator holds it while the pen is in the dummy)
  Splinter  {"station":"splinter","type":"touch","pad":"edge","electrode":7}  (MPR121 pads 7/10 =
                                                        skin around the wound -> "Ouch!")
            {"station":"splinter","type":"removed"}  (Wizard-of-Oz dashboard button)

All five are scored at the same time (no treatment order). observe() keeps the live readouts
current for every event; on_event() scores it only while the game is ACTIVE and the condition
is still untreated.

Evaluators return a list of actions for the engine:
  {"kind":"say","line":<line id>}        feedback line (rate-limited here)
  {"kind":"progress"}                    resets the hint timer
  {"kind":"mistake","reason":...}        -3 health
  {"kind":"success"}                     challenge complete
  {"kind":"cue","name":..., ...}         instant robot reflex (e.g. CPR beat nod)
"""

from __future__ import annotations

import time


class Evaluator:
    station = ""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self._said: dict[str, float] = {}
        self.reset()

    def reset(self) -> None:
        self.done = False

    # helpers -----------------------------------------------------------------
    def say(self, line: str, now: float, cooldown: float = 4.0) -> list[dict]:
        last = self._said.get(line, -1e9)
        if now - last < cooldown:
            return []
        self._said[line] = now
        return [{"kind": "say", "line": line}]

    def observe(self, evt: dict) -> None:
        """Update live readouts from any event (always called, even when not scoring)."""

    def on_event(self, evt: dict, now: float) -> list[dict]:
        return []

    def tick(self, now: float) -> list[dict]:
        return []

    def display(self) -> dict:
        """Numbers shown on the dashboard for this station."""
        return {}


# -----------------------------------------------------------------------------
class CPR(Evaluator):
    station = "cpr"

    def reset(self) -> None:
        super().reset()
        self.good = 0
        self.presses = 0
        self.bad_streak = 0
        self.last_t: float | None = None
        self.bpm = 0.0
        self.intervals: list[float] = []

    def on_event(self, evt, now):
        if evt.get("type") != "press" or self.done:
            return []
        t = now  # server receive time: one clock for every source
        acts = [{"kind": "cue", "name": "cpr_press"}]
        self.presses += 1
        if self.last_t is not None:
            dt = t - self.last_t
            if 0.15 < dt < 3.0:
                self.intervals = (self.intervals + [dt])[-6:]
                self.bpm = 60.0 / (sum(self.intervals) / len(self.intervals))
                lo, hi = self.cfg["good_interval_min_s"], self.cfg["good_interval_max_s"]
                if lo <= dt <= hi:
                    self.good += 1
                    self.bad_streak = 0
                    acts.append({"kind": "progress"})
                    if self.good in (5, 10):
                        acts += self.say("cpr_good", now, 3)
                else:
                    self.bad_streak += 1
                    acts += self.say("cpr_slower" if dt < lo else "cpr_faster", now, 3)
                    if self.bad_streak >= self.cfg["bad_streak_for_mistake"]:
                        self.bad_streak = 0
                        acts.append({"kind": "mistake", "reason": "CPR rhythm off"})
        else:
            acts.append({"kind": "progress"})
        self.last_t = t
        if self.good >= self.cfg["target_compressions"]:
            self.done = True
            acts.append({"kind": "success"})
        return acts

    def display(self):
        return {"good": self.good, "target": self.cfg["target_compressions"],
                "presses": self.presses, "bpm": round(self.bpm)}


# -----------------------------------------------------------------------------
class Wound(Evaluator):
    station = "wound"

    def reset(self) -> None:
        super().reset()
        self.prox = 0.0
        self.covered = False
        self.hold_start: float | None = None
        self.uncovered_since: float | None = None
        self.held = 0.0

    def _ok(self) -> bool:
        return self.covered

    def observe(self, evt):
        if evt.get("type") != "reading":
            return
        self.prox = float(evt.get("prox", self.prox))
        if "covered" in evt:                      # Pi decided with its own calibration
            self.covered = bool(evt["covered"])
        else:
            self.covered = self.prox >= self.cfg["prox_covered_above"]

    def on_event(self, evt, now):
        if evt.get("type") != "reading" or self.done:
            return []
        return self._update(now)

    def _update(self, now):
        acts = []
        if self._ok():
            self.uncovered_since = None
            if self.hold_start is None:
                self.hold_start = now
                acts.append({"kind": "progress"})
                acts += self.say("wound_holding", now, 6)
            self.held = now - self.hold_start
            if self.held >= self.cfg["hold_seconds"]:
                self.done = True
                acts.append({"kind": "success"})
        else:
            # ignore sensor flicker: only count as lifted after a short grace period
            if self.hold_start is not None and self.uncovered_since is None:
                self.uncovered_since = now
            if self.hold_start is not None and now - self.uncovered_since >= self.cfg.get("release_grace_s", 0.4):
                if now - self.hold_start >= self.cfg["early_release_mistake_after_s"]:
                    acts += self.say("wound_release", now, 4)
                    acts.append({"kind": "mistake", "reason": "pressure released early"})
                self.hold_start = None
                self.uncovered_since = None
                self.held = 0.0
        return acts

    def tick(self, now):
        return [] if self.done else self._update(now)

    def display(self):
        return {"prox": round(self.prox), "covered": self._ok(),
                "held": round(self.held, 1), "target": self.cfg["hold_seconds"]}


# -----------------------------------------------------------------------------
class Fluids(Evaluator):
    station = "fluids"

    def reset(self) -> None:
        super().reset()
        self.level = float(self.cfg["start_level"])
        self.pos0: float | None = None
        self.green_start: float | None = None
        self.held = 0.0
        self.over = False

    def observe(self, evt):
        step = self.cfg["level_per_encoder_step"]
        if evt.get("type") == "turn":
            self.level += float(evt.get("delta", 0)) * step
        elif evt.get("type") == "position":
            v = float(evt.get("value", 0))
            if self.pos0 is None:
                self.pos0 = v
            self.level = self.cfg["start_level"] + (v - self.pos0) * step
        elif evt.get("type") == "level":          # direct level (virtual slider)
            self.level = float(evt.get("value", self.level))
        self.level = max(0.0, min(100.0, self.level))

    def on_event(self, evt, now):
        if self.done or evt.get("type") not in ("turn", "position", "level"):
            return []
        acts = [{"kind": "progress"}]
        return acts + self._update(now)

    def _update(self, now):
        acts = []
        lo, hi = self.cfg["green_min"], self.cfg["green_max"]
        if self.level > self.cfg["overfill_above"]:
            if not self.over:
                self.over = True
                acts += self.say("fluids_over", now, 3)
                acts.append({"kind": "mistake", "reason": "fluid overload"})
        elif self.level < self.cfg["overfill_above"] - 5:
            self.over = False
        if lo <= self.level <= hi:
            if self.green_start is None:
                self.green_start = now
                acts += self.say("fluids_green", now, 5)
            self.held = now - self.green_start
            if self.held >= self.cfg["hold_seconds"]:
                self.done = True
                acts.append({"kind": "success"})
        else:
            self.green_start = None
            self.held = 0.0
        return acts

    def tick(self, now):
        return [] if self.done else self._update(now)

    def display(self):
        return {"level": round(self.level, 1), "green_min": self.cfg["green_min"],
                "green_max": self.cfg["green_max"], "over": self.cfg["overfill_above"],
                "held": round(self.held, 1), "target": self.cfg["hold_seconds"]}


# -----------------------------------------------------------------------------
class EpiPen(Evaluator):
    """The operator holds the dashboard's Administer button for as long as the pen is in the
    dummy; while it is held the IMU must stay within the angle threshold of vertical."""
    station = "epipen"

    def reset(self) -> None:
        super().reset()
        self.angle = 90.0
        self.gyro = 0.0
        self.administering = False
        self.straight_since: float | None = None
        self.held = 0.0
        self.tilt_flagged = False
        self.contact = False          # operator's Administer button (pen in the dummy)
        self.x = self.y = None        # X/Y tilt, when the source measures them

    def _straight(self) -> bool:
        return abs(self.angle) <= self.cfg["max_angle_from_vertical_deg"]

    def observe(self, evt):
        if evt.get("type") == "imu":
            self.angle = float(evt.get("angle_deg", self.angle))
            self.gyro = float(evt.get("gyro_dps", self.gyro))
            # X/Y tilt only if the source measures both (demo sliders); the Pi IMU sends one angle
            self.x = evt.get("x_deg")
            self.y = evt.get("y_deg")
        elif evt.get("type") == "administer":
            self.contact = bool(evt.get("on"))

    def on_event(self, evt, now):
        if self.done:
            return []
        typ = evt.get("type")
        if typ == "imu":
            return self._update(now)
        if typ == "administer":
            on = bool(evt.get("on"))
            if on and not self.administering:
                self.administering, self.tilt_flagged, self.straight_since, self.held = True, False, None, 0.0
                acts = [{"kind": "progress"}]
                if self._straight():
                    self.straight_since = now
                    acts += [{"kind": "cue", "name": "count_start"}] + self.say("epipen_counting", now, 5)
                return acts + self._update(now)
            if not on and self.administering:
                self.administering, self.straight_since = False, None
                if self.held > 0.3:
                    acts = self.say("epipen_released", now, 4)
                else:
                    acts = []
                self.held = 0.0
                return acts
        return []

    def _update(self, now):
        if not self.administering:
            return []
        if not self._straight():
            self.straight_since, self.held = None, 0.0
            acts = self.say("epipen_tilt", now, 3)
            if not self.tilt_flagged:
                self.tilt_flagged = True
                acts.append({"kind": "mistake", "reason": "EpiPen not straight"})
            return acts
        if self.straight_since is None:
            self.straight_since = now
            self.tilt_flagged = False
            return [{"kind": "progress"}, {"kind": "cue", "name": "count_start"}] + self.say("epipen_counting", now, 5)
        self.held = now - self.straight_since
        if self.held >= self.cfg["hold_seconds"]:
            self.done = True
            return [{"kind": "success"}]
        return []

    def tick(self, now):
        return [] if self.done else self._update(now)

    def display(self):
        return {"angle": round(self.angle, 1), "gyro": round(self.gyro), "straight": self._straight(),
                "pressed": self.administering, "contact": self.contact, "x": self.x, "y": self.y, "held": round(self.held, 1),
                "target": self.cfg["hold_seconds"], "max_angle": self.cfg["max_angle_from_vertical_deg"]}


# -----------------------------------------------------------------------------
class Splinter(Evaluator):
    """Removing the splinter is judged by the operator (Wizard-of-Oz button); the MPR121
    pads around the wound catch tweezers touching the skin."""
    station = "splinter"

    def reset(self) -> None:
        super().reset()
        self.edge_touches = 0
        self.touching = False

    def observe(self, evt):
        if evt.get("pad") == "edge" and evt.get("type") in ("touch", "release"):
            self.touching = evt["type"] == "touch"

    def on_event(self, evt, now):
        if self.done:
            return []
        typ, pad = evt.get("type"), evt.get("pad")
        if typ == "touch" and pad == "edge":
            self.edge_touches += 1
            return [{"kind": "cue", "name": "ouch"}] + self.say("splinter_ouch", now, 2.5) + \
                [{"kind": "mistake", "reason": "touched the skin"}]
        if typ == "removed":
            self.done = True
            return [{"kind": "progress"}, {"kind": "success"}]
        return []

    def display(self):
        return {"edge_touches": self.edge_touches, "touching": self.touching, "removed": self.done}


EVALUATORS = {"cpr": CPR, "wound": Wound, "fluids": Fluids, "epipen": EpiPen, "splinter": Splinter}


def make_evaluators(cfg: dict) -> dict[str, Evaluator]:
    return {name: cls(cfg["challenges"][name]) for name, cls in EVALUATORS.items()}


def now() -> float:
    return time.monotonic()
