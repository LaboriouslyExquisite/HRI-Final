"""Story mode: practice round, one patient story, wrong-station explanations and debrief.

Added on top of the five-condition game (game.story.enabled in config.json). When it is on:
  INTRO -> PRACTICE (one minute, every station once) -> STORY (Reachy tells the story of one
  patient, Alex, with three problems at once; there is one dummy) -> ACTIVE (only those three
  conditions are live) -> DEBRIEF (one short biology explanation per problem) -> END.

Each scenario is one part of Alex's story and belongs to one station. The story only gives
symptoms; the team has to work out which stations Alex needs. Content is written for grades 7-8 and tied to the
New York State middle-school life-science standards already in education/curriculum.json
(MS-LS1-3 interacting body systems, MS-LS1-8 sensory receptors, MS-LS1-2 cell parts).

All text is registered as script lines at import, so the engine speaks it with say().
"""

from __future__ import annotations

import random

from . import script

# One patient (the dummy), Alex, with three problems at once. Each scenario is one part of
# Alex's story: event (symptoms only), problem (short name), clue (first hint),
# explain (debrief biology), standard.
PATIENT = "Alex"

SCENARIOS = [
    # ---------------------------------------------------------------- Fluids: dehydration
    dict(id="race", station="fluids", problem="dehydration",
         event="Alex ran a long race on a very hot day without drinking any water. "
               "Alex is very thirsty and dizzy, and Alex's heart is racing.",
         clue="Think about the hot race with no water, and how thirsty Alex is. "
              "Which station refills the body?",
         explain="Alex sweated out a lot of water and salt, so there was less blood in the vessels "
                 "and the heart raced to keep up. IV fluids refill the blood. Keeping water and "
                 "salt balanced is called homeostasis.",
         standard="MS-LS1-3"),
    dict(id="flu", station="fluids", problem="dehydration",
         event="Alex has had a stomach bug for two days and keeps throwing up. "
               "Alex's mouth is dry and Alex feels weak.",
         clue="Think about two days of throwing up and a dry mouth. Which station replaces lost water?",
         explain="Alex lost water every time Alex was sick, so the body's cells did not have enough. "
                 "IV fluids put water and salt straight into the blood. Keeping the body's water "
                 "level steady is homeostasis.",
         standard="MS-LS1-3"),
    # ---------------------------------------------------------------- Splinter: skin barrier
    dict(id="treehouse", station="splinter", problem="the splinter",
         event="Alex slid down a wooden railing in a treehouse. Something is stuck in Alex's palm, "
               "the skin around it is red, and it stings.",
         clue="Think about the wooden railing and the red, stinging spot in Alex's palm. "
              "Which station takes it out?",
         explain="Alex had a splinter. Skin is the body's barrier against germs, and the splinter "
                 "broke through it, so white blood cells rushed in and made it red. Pain receptors "
                 "in the skin sent signals to the brain, which is why it stung.",
         standard="MS-LS1-8"),
    dict(id="dock", station="splinter", problem="the splinter",
         event="Alex walked barefoot on an old wooden dock. Something is stuck in Alex's heel, "
               "and it hurts with every step.",
         clue="Think about the old wooden dock and the sore heel. Which station helps?",
         explain="Alex had a splinter in the heel. Sensory receptors in the skin felt the pressure "
                 "with every step and the nervous system sent pain signals. Taking it out gently "
                 "lets the skin close and keep germs out.",
         standard="MS-LS1-8"),
    # ---------------------------------------------------------------- EpiPen: allergic reaction
    dict(id="peanut", station="epipen", problem="the allergic reaction",
         event="At a birthday party, Alex ate a cookie that had peanuts in it. Now Alex's lips are "
               "swelling, there are itchy red bumps, and Alex is wheezing.",
         clue="Think about the peanut cookie, the swelling and the wheezing. "
              "Which station helps an allergic reaction?",
         explain="Alex had an allergic reaction. The immune system treated peanut protein like a "
                 "germ and released histamine, which made the airways swell. Epinephrine, a hormone, "
                 "relaxes the airway muscles so air can flow again.",
         standard="MS-LS1-3"),
    dict(id="bee", station="epipen", problem="the allergic reaction",
         event="At soccer practice, a bee stung Alex. Alex's face got puffy, hives are spreading, "
               "and Alex's voice sounds hoarse.",
         clue="Think about the bee sting, the puffy face and the hoarse voice. "
              "Which station helps an allergic reaction?",
         explain="Alex had an allergic reaction to bee venom. The immune system overreacted and "
                 "released histamine, so the throat started to swell. Epinephrine opens the "
                 "airways, showing how the immune, respiratory and circulatory systems connect.",
         standard="MS-LS1-3"),
    # ---------------------------------------------------------------- Wound: bleeding
    dict(id="bunkbed", station="wound", problem="the bleeding",
         event="Alex fell out of the top bunk bed and cut an arm on the metal frame. "
               "Blood is soaking through the sleeve.",
         clue="Think about the fall from the bunk bed and the blood soaking the sleeve. "
              "Which station stops bleeding?",
         explain="Alex's cut broke open blood vessels. Pressing on the wound slows the blood so "
                 "platelets, tiny cell pieces in the blood, can stick together and make a clot. "
                 "Blood carries oxygen to every cell, so the body needs to keep it inside.",
         standard="MS-LS1-3"),
    dict(id="kitchen", station="wound", problem="the bleeding",
         event="While Alex was slicing apples, the knife slipped. "
               "The cut on Alex's hand is bleeding fast and will not stop.",
         clue="Think about the knife cut that will not stop bleeding. Which station helps?",
         explain="Alex's cut opened small blood vessels in the hand. Steady pressure lets platelets "
                 "and clotting proteins seal the hole. Blood carries oxygen to every cell, so "
                 "the body works hard to keep it inside.",
         standard="MS-LS1-3"),
    # ---------------------------------------------------------------- CPR: heart stopped
    dict(id="collapse", station="cpr", problem="the stopped heart",
         event="Alex collapsed to the floor. Alex is not breathing and nobody can feel a pulse.",
         clue="Think about it: no breathing and no pulse means the heart stopped. "
              "Which station keeps blood moving?",
         explain="Alex's heart stopped pumping. Chest compressions squeeze the heart by hand so "
                 "blood keeps carrying oxygen to the brain. Brain cells need oxygen all the time, "
                 "so the circulatory and respiratory systems must work together.",
         standard="MS-LS1-3"),
    dict(id="blue", station="cpr", problem="the stopped heart",
         event="Alex suddenly fell over and is not breathing. Alex's lips are turning blue.",
         clue="Think about it: Alex is not breathing and the lips are blue. "
              "Which station pumps blood for the heart?",
         explain="Alex's heart stopped. Blue lips mean the blood was not getting oxygen. "
                 "Compressions push blood from the heart through the body, buying time "
                 "until the heart can beat again.",
         standard="MS-LS1-3"),
]

# order the parts are told in, so the story makes sense (a collapse comes last)
STORY_ORDER = ["fluids", "splinter", "epipen", "wound", "cpr"]
LEADS = ["First,", "Then,", "Finally,", "And", "And"]

BY_ID = {s["id"]: s for s in SCENARIOS}
BY_STATION: dict[str, list[dict]] = {}
for _s in SCENARIOS:
    BY_STATION.setdefault(_s["station"], []).append(_s)

# What each station is for, said when the team uses one that no patient needs.
WRONG = {
    "cpr": "That is CPR. It is for when the heart has stopped and the person is not breathing. "
           "Alex's heart is still beating. Listen to the symptoms again.",
    "wound": "That is the wound station. It is for a cut that is bleeding a lot. "
             "Alex is not bleeding badly. Think about the symptoms again.",
    "fluids": "That is the fluid station. It is for someone who lost too much water, from heat or "
              "being sick. Alex is not dehydrated. Think about the story again.",
    "epipen": "That is the EpiPen. It is for a serious allergic reaction with swelling, hives or "
              "wheezing. Alex does not have those signs. Think about what you heard.",
    "splinter": "That is the splinter station. It is for something stuck in the skin. "
                "Alex does not have a splinter. Listen to the symptoms again.",
}

PRACTICE = {   # short, so the team has time to try each station after Reachy finishes
    "cpr": "First, CPR. Push the red heart hard and fast, to the beat of my head. Try it!",
    "wound": "Next, the wound. Cover it with the gauze and press down. Try it!",
    "fluids": "Next, fluids. Turn the knob until the bag reaches the green zone. Try it!",
    "epipen": "Next, the EpiPen. Hold it straight against the thigh and keep it still. Try it!",
    "splinter": "Last, the splinter. Lift it out with the tweezers, and don't touch the skin. Try it!",
}

# first touch of the station being practiced
PRACTICE_ACK = {
    "cpr": "Yes! Keep pushing to my beat.",
    "wound": "Good, keep pressing.",
    "fluids": "Good, keep turning.",
    "epipen": "Good, now hold it still.",
    "splinter": "Careful and steady.",
}

NICELY_DONE = ["Nicely done!", "Great job, you've got it!", "Perfect, that's how it's done!",
               "Nicely done, team!", "Excellent work!"]

# first time the team uses a station Alex really needs (story mode replaces the <station>_brief line)
RIGHT = {
    "cpr": "Nicely done, Alex needs CPR! Push hard and fast to my beat.",
    "wound": "Nicely done, that bleeding needs pressure! Keep pressing for five seconds.",
    "fluids": "Nicely done, Alex needs fluids! Fill the bag to the green zone and hold it.",
    "epipen": "Nicely done, that's an allergic reaction! Hold the EpiPen straight and still.",
    "splinter": "Nicely done, let's get that splinter out! Steady hands.",
}

ORDINAL = ["one", "two", "three", "four", "five"]


def _register() -> None:
    L = script.LINES
    L["intro_story"] = dict(
        text="Hello team! I am Doctor H3-A1TH, your head surgeon. First we will do a one minute "
             "practice round so you learn every station. Then real patients will arrive.",
        gesture="scan", gaze="players")
    for st, text in PRACTICE.items():
        L[f"practice_{st}"] = dict(text=text, gesture="look", gaze=st)
    for st, text in PRACTICE_ACK.items():
        L[f"practice_ack_{st}"] = dict(text=text, gesture="nod", gaze=st)
    for st, text in RIGHT.items():
        L[f"right_{st}"] = dict(text=text, gesture="nod", gaze=st)
    for i, text in enumerate(NICELY_DONE):
        L[f"practice_good{i}"] = dict(text=text, gesture="celebrate", gaze="players")
    L["practice_good"] = dict(text="Nicely done!", gesture="celebrate", gaze="players")
    L["practice_skip"] = dict(text="Good try! Moving on.",
                              gesture="nod", gaze="players")
    L["practice_wait"] = dict(text="Wait for it! We are practicing {station} right now.",
                              gesture="tilt", gaze="players")
    L["practice_end"] = dict(text="Practice is over. Get ready, our patient is arriving!",
                             gesture="scan", gaze="players")
    L["story_intro"] = dict(
        text="Our patient today is Alex, age 13. Alex has three problems at once. Listen carefully, "
             "the symptoms tell you which stations to use.",
        gesture="look", gaze="players")
    for s in SCENARIOS:
        ev = s["event"] if s["event"].startswith(PATIENT) else s["event"][0].lower() + s["event"][1:]
        L[f"story_{s['id']}"] = dict(text="{lead} " + ev, gesture="look", gaze="players")
        L[f"clue_{s['id']}"] = dict(text=s["clue"], gesture="tilt", gaze="players")
        L[f"explain_{s['id']}"] = dict(text="{verdict} " + s["explain"], gesture="look", gaze="players")
    L["story_go"] = dict(text="Alex needs three treatments. Use only the stations that match "
                              "the symptoms. Go, team!",
                         gesture="celebrate", gaze="players")
    for st, text in WRONG.items():
        L[f"wrong_{st}"] = dict(text=text, gesture="shake", gaze=st)
    L["wrong_again"] = dict(text="Not that station. Think about the symptoms.", gesture="shake", gaze=None)
    L["win_story"] = dict(text="Good job, team! Alex is stable. Let's review what happened.",
                          gesture="nod", gaze="players")
    L["lose_story"] = dict(text="Alex needs more help, so I will take over now. "
                                "Let's learn from what happened.", gesture="bow", gaze="players")
    L["timeup_story"] = dict(text="Time is up! You treated {tokens} of Alex's {total} problems. "
                                  "Let's review what happened.", gesture="bow", gaze="players")
    L["rescue_story"] = dict(text="Let me step in and help. Let's review what happened.",
                             gesture="bow", gaze="players")
    L["debrief_close"] = dict(text="Your body systems work together to keep you alive. "
                                   "Good job today, doctors!", gesture="nod", gaze="players")
    L["questions_open"] = dict(text="Do you have any general science questions for me? You have {left} left. "
                                    "Say Hey H3, then your question. For example: Hey H3, why does my "
                                    "heart beat faster when I run?", gesture="look", gaze="players")
    L["questions_close"] = dict(text="That's all our time. Thank you for your great questions, doctors!",
                                gesture="bow", gaze="players")


_register()


def pick(stations: list[str], count: int, fixed: list[str] | None = None,
         rng: random.Random | None = None) -> list[dict]:
    """Choose `count` scenarios for different stations (or the fixed ids from config, for tests)."""
    if fixed:
        chosen = [BY_ID[i] for i in fixed if i in BY_ID]
        if chosen:
            return sorted(chosen, key=lambda s: STORY_ORDER.index(s["station"]))
    rng = rng or random.Random()
    picked = rng.sample([s for s in stations if s in BY_STATION], k=min(count, len(stations)))
    chosen = [rng.choice(BY_STATION[st]) for st in picked]
    return sorted(chosen, key=lambda s: STORY_ORDER.index(s["station"]))


def verdict(s: dict, treated: bool) -> str:
    name = script.STATION_NAMES[s["station"]]
    if treated:
        return f"For {s['problem']}, you were right to use {name}."
    return f"{s['problem'][0].upper() + s['problem'][1:]} still needed {name}."
