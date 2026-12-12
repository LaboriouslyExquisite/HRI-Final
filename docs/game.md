# Game design and rules

Dr. H3-A1TH teaches grades 6–8 life science through first aid. It targets the standard on the body as a system of interacting subsystems (NGSS MS-LS1-3), and the splinter station adds the skin's role in protection (MS-LS1-8). All values below come from `config.json`.

![Game finite-state machine](figures/fig4_game_fsm.png)

## Phases

| Phase | Length | What happens |
|---|---|---|
| Introduction | About 15 s | The operator starts the game; Dr. H3-A1TH greets the team and explains the practice round |
| Practice | 1:00 | The robot teaches each station in turn, and the team gets about 5 s to try each one. Health starts at 33% and drifts down but never below 5%, so the team cannot lose |
| Story | About 40 s | Health resets to 100%. The robot describes three random problems using symptoms only |
| Treatment | Up to 3:00 | The three problems are live at once and can be treated in any order |
| Debrief | About 1 min | The robot gives a verdict and one biology explanation per problem, then opens question time ("Hey H3") |

## Scoring

| Rule | Value |
|---|---|
| Health drain | With nothing treated, the live problems drain health from 100% to 0% in 2:30, each an equal share |
| Treated problem | +10 health and one token |
| Mistake (for example, touching the skin with the tweezers) | −3 health, at most once every 4 s |
| Wrong station (not one of Alex's problems) | −3 health once, plus an explanation of what that station is for |
| Hints | After 15, 30, and 45 s without progress: a clue, a clearer cue, then a demonstration |
| Robot mood | Calm above 60% health, concerned from 30% to 60%, urgent below 30% |
| Endings | Win (all three treated), lose (health reaches 0; the robot "takes over"), time-up, or rescue (operator) |

## Stations

| Station | Sensor | Success | Mistake | Robot feedback |
|---|---|---|---|---|
| CPR | Qwiic Button under the heart | 15 presses, each 0.46–0.66 s apart (about 90–130 per minute) | 4 badly timed presses in a row | 110 bpm head-bob metronome; "faster" or "slower" |
| Wound care | VCNL4040 proximity sensor | Gauze held over the wound for 5 s | Lifting the gauze after more than 1 s | Countdown; reminder to keep pressing |
| IV fluids | Rotary encoder in the IV bag | Fluid level held in the green band (55–75%) for 3 s | Overfilling above 90% | The gauge on the monitor turns green |
| EpiPen | LSM6DS3 IMU in the pen, plus the operator's **Administer** button | Pen within 20° of vertical for 3 s while the operator holds **Administer** | Tilting the pen during the injection | The robot counts to three |
| Splinter | MPR121 copper pads around the splinter, plus the operator's **Splinter removed** button | The operator confirms the splinter is out | Tweezers touching the skin | "Ouch!" and a wince |

## Patient scenarios

Each game draws three problems for three different stations from these ten scenarios (`game/scenarios.py`). The robot reads only the symptoms; the team must decide which station each problem needs.

| Station | Scenario | What the robot says happened |
|---|---|---|
| IV fluids | Race | Alex ran a long race on a very hot day without drinking water and is thirsty, dizzy, and has a racing heart |
| IV fluids | Flu | Alex has had a stomach bug for two days, keeps throwing up, and feels weak |
| Splinter | Treehouse | Something is stuck in Alex's palm after sliding down a wooden railing |
| Splinter | Dock | Something is stuck in Alex's heel after walking barefoot on an old dock |
| EpiPen | Peanut | After a cookie with peanuts, Alex's lips swell, red bumps appear, and Alex is wheezing |
| EpiPen | Bee | After a bee sting, Alex's face is puffy, hives are spreading, and Alex's voice is hoarse |
| Wound care | Bunk bed | Alex cut an arm on a metal bed frame, and blood is soaking through the sleeve |
| Wound care | Kitchen | A knife slipped while Alex was slicing apples, and the cut will not stop bleeding |
| CPR | Collapse | Alex collapsed, is not breathing, and has no pulse |
| CPR | Blue lips | Alex fell over, is not breathing, and Alex's lips are turning blue |

## Robot behavior

Dr. H3-A1TH speaks every instruction, story line, hint, and explanation, and the student monitor subtitles each line. During play, the robot turns its head toward the station being worked on, nods, winces at mistakes, and celebrates successes. Its antenna posture and breathing speed shift with Alex's health. Students can say "Hey H3" at any time to ask a science question. The robot answers in two sentences, and Alex's health stops draining while it answers.
