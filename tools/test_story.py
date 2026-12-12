#!/usr/bin/env python3
"""Story-mode test, in process (no server, no robot): drives the engine clock directly.

Checks: INTRO -> PRACTICE (every station once) -> STORY (three patient stories) -> ACTIVE
with only those three conditions live; a station no patient needs gets its explanation and a
penalty once; a mid-game question holds the health drain; treating the three wins; the
debrief explains each patient; a team that does nothing loses and still gets the debrief.

    PYTHONPATH=. python tools/test_story.py
"""
from __future__ import annotations

import asyncio
import copy
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from game.engine import CONDITIONS, GameEngine  # noqa: E402

CFG = json.loads((ROOT / "config.json").read_text())
FAILS = []


def check(ok, msg):
    print(("  ok   " if ok else "  FAIL ") + msg)
    if not ok:
        FAILS.append(msg)


def make(fixed=None):
    cfg = copy.deepcopy(CFG)
    cfg["game"]["story"]["enabled"] = True
    cfg["game"]["story"]["fixed_scenarios"] = fixed or []
    said, robot = [], []

    async def to_robot(m):
        robot.append(m)
        if m.get("type") == "say":
            said.append(m["id"])

    async def to_dash(m):
        pass
    eng = GameEngine(cfg, to_robot, to_dash, Path(tempfile.mkdtemp()))
    return eng, said, robot


async def run_until(eng, cond, limit_s=400, dt=0.1):
    t = 0.0
    while not cond() and t < limit_s:
        await eng._tick(dt)
        t += dt
    return cond()


async def test_win():
    print("story game, team treats the right three")
    eng, said, robot = make(["peanut", "bunkbed", "race"])     # told in story order: race, peanut, bunkbed
    await eng.start(4)
    check(said[0] == "intro_story", "intro_story spoken first")
    check(await run_until(eng, lambda: eng.phase == "PRACTICE"), "PRACTICE after intro")
    # practice: using another station gets a response; the taught station acks and says "nicely done"
    check(await run_until(eng, lambda: eng.practice_station() == "wound" and eng.practice_t is not None
                          and not eng.speaking()), "practice reaches the wound, team's turn")
    await eng.sensor({"station": "cpr", "type": "press"})
    check("practice_wait" in said, "other station during practice -> 'wait for it'")
    check(await run_until(eng, lambda: eng.practice_station() == "splinter" and eng.practice_t is not None
                          and not eng.speaking()), "practice reaches the splinter")
    await eng.sensor({"station": "splinter", "type": "removed"}, source="operator")
    check("practice_ack_splinter" in said, "first touch acknowledged")
    check(eng.time_left <= 60 and eng.max_seconds == 60, f"tutorial clock is 1:00 ({eng.time_left:.0f}s left)")
    check(eng.health < 33, f"tutorial health starts at 33 and drops ({eng.health:.1f})")
    check(await run_until(eng, lambda: eng.phase == "STORY"), "STORY after practice")
    check(eng.elapsed - eng.phase_t < 1 and eng.time_left == 180, "STORY shows the full 3:00 game clock")
    check("practice_good0" in said, "success -> 'Nicely done!'")
    check(bool(eng.practice_skipped), "untried station is skipped after its try window")
    check(eng.health == 100, f"the game starts at 100% health ({eng.health})")
    check(all(f"practice_{c}" in said for c in CONDITIONS), "practice visits all five stations")
    check(eng.active == ["fluids", "epipen", "wound"], f"active = scenario stations ({eng.active})")
    check(await run_until(eng, lambda: eng.phase == "ACTIVE"), "ACTIVE after the stories")
    check([x for x in said if x.startswith("story_")] == ["story_intro", "story_race", "story_peanut",
                                                            "story_bunkbed", "story_go"], "Alex's story told in order")
    check(abs(eng.time_left - CFG["game"]["story"]["game_seconds"]) < 0.2, f"game clock starts at ACTIVE ({eng.time_left})")
    snap = eng.snapshot()
    check(snap["order"] == eng.active and len(snap["story"]["scenarios"]) == 3, "snapshot shows Alex's 3 problems")
    check(set(eng.drains()) <= {"epipen", "wound", "fluids", "severity"}, f"only live conditions drain ({eng.drains()})")

    # right station: "Nicely done" + instructions
    await eng.sensor({"station": "fluids", "type": "turn", "delta": 1})
    await run_until(eng, lambda: "right_fluids" in said, limit_s=30)
    check("right_fluids" in said, "right station -> 'Nicely done, Alex needs fluids'")
    await run_until(eng, lambda: not eng.speaking() and not eng.say_queue, limit_s=30)

    # wrong station: CPR is not needed
    h = eng.health
    eng.speech_busy_until = 0
    await eng.sensor({"station": "cpr", "type": "press"})
    check("wrong_cpr" in said, "wrong station explained (wrong_cpr)")
    check(eng.health == h - 3 and eng.mistakes == 1, "wrong station costs 3 health once")
    await eng.sensor({"station": "cpr", "type": "press"})
    check(eng.mistakes == 1 and eng.evals["cpr"].presses == 0, "repeat within cooldown: no penalty, not scored")

    # mid-game question holds the drain
    await run_until(eng, lambda: not eng.speaking())
    eng.question_asked(5.0)
    h = eng.health
    await run_until(eng, lambda: False, limit_s=4.0)
    check(abs(eng.health - h) < 1e-6, "no health loss while a question is answered")

    for st in ["epipen", "wound", "fluids"]:
        await eng.command("mark_done", {"station": st})
    check(await run_until(eng, lambda: eng.phase in ("DEBRIEF", "END")), "game ends after the three")
    check(eng.outcome == "win", f"outcome win ({eng.outcome})")
    check(await run_until(eng, lambda: eng.phase == "END"), "debrief finishes")
    tail = said[said.index("win_story"):]
    check(tail == ["win_story", "explain_race", "explain_peanut", "explain_bunkbed", "debrief_close",
                   "questions_open", "questions_close"], f"debrief explains each patient, then question time ({tail})")
    check(eng.time_left == 0, "question time runs until the game clock ends")


async def test_lose():
    print("story game, team does nothing")
    eng, said, _ = make()
    await eng.start(4)
    check(await run_until(eng, lambda: eng.phase == "ACTIVE"), "reaches ACTIVE")
    check(len(eng.active) == 3 and len(set(eng.active)) == 3, f"3 different random conditions ({eng.active})")
    check(await run_until(eng, lambda: eng.phase == "END", limit_s=600), "game ends")
    check(eng.outcome in ("lose", "timeup"), f"outcome lose/timeup ({eng.outcome})")
    check(sum(x.startswith("explain_") for x in said) == 3, "debrief still explains all three")
    tail = said[said.index("debrief_close"):]
    check(tail == ["debrief_close", "questions_open", "questions_close"],
          f"Reachy always asks for questions after 'Good job today, doctors' ({tail})")
    check(any(x.startswith("clue_") for x in said), "first hint points at the symptoms (clue_)")


async def test_legacy():
    print("story mode off: original five-condition game")
    cfg = copy.deepcopy(CFG)
    cfg["game"]["story"]["enabled"] = False
    said = []

    async def to_robot(m):
        if m.get("type") == "say":
            said.append(m["id"])

    async def nop(m):
        pass
    eng = GameEngine(cfg, to_robot, nop, Path(tempfile.mkdtemp()))
    await eng.start(4)
    check(said == ["intro"], "original intro")
    check(await run_until(eng, lambda: eng.phase == "ACTIVE"), "INTRO -> ACTIVE directly")
    check(eng.active == CONDITIONS, "all five live")


async def main():
    await test_win()
    await test_lose()
    await test_legacy()
    print("\nALL OK" if not FAILS else f"\n{len(FAILS)} FAILED")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    asyncio.run(main())
