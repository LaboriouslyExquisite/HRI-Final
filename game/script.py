"""Dr. H3-A1TH dialogue script.

Every line Reachy says lives here (line id -> text, gesture, gaze). Lines are kept
short so a whole game fits in the 4-minute session cap. All conditions run at the same
time: a "<station>_brief" line is spoken the first time the team starts on that condition. Text uses {role} and
{station} placeholders that the engine fills in.

Gestures understood by robot/reachy_client.py:
  nod, shake, tilt, celebrate, wince, worried, look, scan, bow, count
Gaze targets: players, dashboard, cpr, wound, fluids, epipen, splinter
"""

STATION_NAMES = {
    "cpr": "CPR",
    "wound": "wound care",
    "fluids": "fluid management",
    "epipen": "EpiPen",
    "splinter": "splinter removal",
}

# ----------------------------------------------------------------------------
# Session-level lines
# ----------------------------------------------------------------------------
LINES = {
    "intro": dict(
        text="Hello team! I am Doctor H3-A1TH, your head surgeon. Our patient has five problems "
             "at the same time: no heartbeat, bleeding, low fluids, an allergic reaction and a splinter. "
             "Split up, work together, and watch the health bar!",
        gesture="scan", gaze="players"),
    "role": dict(
        text="{role} badge, you lead {station}. Everyone else, help and watch.",
        gesture="look", gaze="players"),

    # ------------------------------------------------------------------ CPR
    "cpr_brief": dict(
        text="CPR: press the heart hard and fast, about two pushes every second. Follow my head!",
        gesture="look", gaze="cpr"),
    "cpr_faster": dict(text="Faster!", gesture="nod", gaze="cpr"),
    "cpr_slower": dict(text="A little slower.", gesture="tilt", gaze="cpr"),
    "cpr_good": dict(text="Great rhythm, keep going!", gesture="nod", gaze="cpr"),
    "cpr_hint1": dict(text="What do you think the heart needs to move blood around the body?",
                      gesture="tilt", gaze="cpr"),
    "cpr_hint2": dict(text="Push the red heart in a steady beat, like a song at a fast walking pace.",
                      gesture="count", gaze="cpr"),
    "cpr_hint3": dict(text="Watch me. Push every time my head bobs. Push, push, push!",
                      gesture="count", gaze="cpr"),
    "cpr_success": dict(
        text="Excellent! Compressions squeeze the heart so blood carries oxygen to the brain.",
        gesture="celebrate", gaze="players"),

    # ------------------------------------------------------------------ Wound
    "wound_brief": dict(
        text="Bleeding: cover the wound with gauze and press down for five seconds.",
        gesture="look", gaze="wound"),
    "wound_holding": dict(text="Good, keep pressing!", gesture="nod", gaze="wound"),
    "wound_release": dict(text="Keep the pressure on so the blood can clot!", gesture="worried", gaze="wound"),
    "wound_hint1": dict(text="How could we slow the bleeding down?", gesture="tilt", gaze="wound"),
    "wound_hint2": dict(text="Put the gauze over the wound and press with your palm.",
                        gesture="look", gaze="wound"),
    "wound_hint3": dict(text="Cover it completely and hold it still while I count.",
                        gesture="count", gaze="wound"),
    "wound_success": dict(
        text="Well done! Pressure helps platelets form a clot and keeps germs out.",
        gesture="celebrate", gaze="players"),

    # ------------------------------------------------------------------ Fluids
    "fluids_brief": dict(
        text="Fluids: turn the knob until the bag is in the green zone, then hold it there.",
        gesture="look", gaze="fluids"),
    "fluids_low": dict(text="More fluid, keep turning.", gesture="nod", gaze="fluids"),
    "fluids_green": dict(text="That's the green zone, hold it there!", gesture="nod", gaze="dashboard"),
    "fluids_over": dict(text="Too much fluid! Turn it back down.", gesture="worried", gaze="fluids"),
    "fluids_hint1": dict(text="Look at the screen. Where is the gauge now, and where should it be?",
                         gesture="tilt", gaze="dashboard"),
    "fluids_hint2": dict(text="Turn the knob slowly, not too much and not too little.",
                         gesture="look", gaze="fluids"),
    "fluids_hint3": dict(text="Stop turning when the bar turns green, then wait three seconds.",
                         gesture="count", gaze="dashboard"),
    "fluids_success": dict(
        text="Perfect balance! Your body works to keep water and salt just right. That is called homeostasis.",
        gesture="celebrate", gaze="players"),

    # ------------------------------------------------------------------ EpiPen
    "epipen_brief": dict(
        text="EpiPen: push it straight into the outer thigh and hold it still for a count of three.",
        gesture="look", gaze="epipen"),
    "epipen_tilt": dict(text="Straighten the pen, point it straight at the leg.", gesture="tilt", gaze="epipen"),
    "epipen_counting": dict(text="Hold it. One, two, three.", gesture="count", gaze="epipen"),
    "epipen_moved": dict(text="Keep it still until I finish counting.", gesture="worried", gaze="epipen"),
    "epipen_released": dict(text="Not yet! Keep the pen in until I count to three.", gesture="worried",
                            gaze="epipen"),
    "epipen_hint1": dict(text="Which part of the leg should the pen go into?", gesture="tilt", gaze="epipen"),
    "epipen_hint2": dict(text="The outer thigh. Hold the pen straight, not slanted.",
                         gesture="look", gaze="epipen"),
    "epipen_hint3": dict(text="Point it straight down at the thigh, push, and freeze.",
                         gesture="count", gaze="epipen"),
    "epipen_success": dict(
        text="Great job! Epinephrine opens the airways and helps the heart during an allergic reaction.",
        gesture="celebrate", gaze="players"),

    # ------------------------------------------------------------------ Splinter
    "splinter_brief": dict(
        text="Splinter: pull it out with the tweezers, but don't touch the skin around it.",
        gesture="look", gaze="splinter"),
    "splinter_ouch": dict(text="Ouch! Careful, that's the skin.", gesture="wince", gaze="splinter"),
    "splinter_grabbed": dict(text="Got it, now pull it out gently.", gesture="nod", gaze="splinter"),
    "splinter_hint1": dict(text="Why should we avoid touching the skin around the splinter?",
                           gesture="tilt", gaze="splinter"),
    "splinter_hint2": dict(text="Aim the tweezers at the middle, slowly and steadily.",
                           gesture="look", gaze="splinter"),
    "splinter_hint3": dict(text="Grip only the splinter, then lift straight up.", gesture="count",
                           gaze="splinter"),
    "splinter_success": dict(
        text="Splinter out! Skin is a barrier that keeps germs out, so clean wounds heal better.",
        gesture="celebrate", gaze="players"),

    # ------------------------------------------------------------------ Health reactions
    "mood_concerned": dict(text="Health is dropping, let's keep moving.", gesture="worried", gaze="dashboard"),
    "mood_urgent": dict(text="We need to hurry, team!", gesture="worried", gaze="players"),
    "health_boost": dict(text="", gesture="celebrate", gaze="players"),
    "mistake": dict(text="", gesture="wince", gaze=None),

    # ------------------------------------------------------------------ Endings
    "win": dict(
        text="You did it! The patient is stable. You used CPR, wound care, fluids, an EpiPen and "
             "careful tweezers. You are a fantastic medical team!",
        gesture="celebrate", gaze="players"),
    "lose": dict(
        text="The patient needs more help, so I will take over now. You learned a lot. "
             "Next time, work fast and listen for the hints. Thank you, team!",
        gesture="bow", gaze="players"),
    "timeup": dict(
        text="Time is up! I will finish the last steps. You saved {tokens} of five procedures. "
             "Great teamwork today!",
        gesture="bow", gaze="players"),
    "rescue": dict(
        text="Let me step in and help. Together we saved the patient. Thank you, team!",
        gesture="bow", gaze="players"),

    # ------------------------------------------------------------------ Operator test lines
    "test": dict(text="Hello! This is Doctor H3-A1TH. My connection to the dashboard is working.",
                 gesture="nod", gaze="players"),
}


def render(line_id: str, **fmt) -> dict:
    """Return a copy of a line with placeholders filled in."""
    base = LINES[line_id]
    text = base["text"]
    if fmt:
        try:
            text = text.format(**fmt)
        except (KeyError, IndexError):
            pass
    return {"id": line_id, "text": text, "gesture": base.get("gesture"), "gaze": base.get("gaze")}
