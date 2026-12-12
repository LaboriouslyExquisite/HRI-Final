# Robot control architecture

We built a hybrid deliberative–reactive, closed-loop architecture with a finite-state machine (FSM) at its core. The reactive layer gives feedback within a fraction of a second, and the deliberative layer keeps the game predictable and remembers its state. The loop closes through the students: their actions change the sensor readings, the controller updates health and the robot's behavior, and the robot's feedback changes what the students do next.

![Control architecture](figures/fig3_architecture.png)

A vector version of each figure is in [figures/](figures) as a PDF.

## Inputs and outputs

| Inputs | Outputs |
|---|---|
| Five prop sensors read by the Raspberry Pi 5 | Speech in a custom synthesized voice, and sound effects |
| Reachy's onboard microphone ("Hey H3" questions) | Head gaze toward the station being worked on |
| Operator console (Wizard-of-Oz controls) | Gestures: nod, wince, celebrate, worried, perk, count |
| | Antenna posture and breathing speed that reflect the patient's health |
| | CPR metronome head-bob at 110 beats per minute |
| | Body rotation toward stations beyond the head's range |
| | Student patient monitor with subtitles, and the LED in the CPR button |

## Components

### Reactive layer — `game/challenges.py`

Each station has its own evaluator. It turns a raw sensor event into progress, a mistake, a success, or an instant cue. For example, the CPR evaluator times the gap between presses and asks for "faster" or "slower" when the gap falls outside 0.46–0.66 s. No planning step or language model sits on this path, so feedback arrives within one compression.

### Deliberative layer — `game/engine.py`

The FSM runs at 10 Hz and moves the game through IDLE, INTRO, PRACTICE, STORY, ACTIVE, DEBRIEF, and END. It tracks Alex's health, the clocks, the three live problems, hint levels, mistakes, and wrong stations. It also decides the ending and which scripted line the robot says next. The scripted lines are in `game/script.py`, and the ten patient scenarios are in `game/scenarios.py`.

### Game server — `game/server.py`

A FastAPI server connects the parts over WebSockets:

| Endpoint | Direction | Content |
|---|---|---|
| `/ws/sensors` | Pi → server | One JSON event per sensor reading |
| `/ws/robot` | server ↔ robot | Behavior commands (`say`, `gaze`, `mood`, `gesture`, `metronome`, `cue`) and transcribed questions |
| `/ws/dashboard` | server ↔ browser | A state snapshot every 0.2 s, and operator commands |

The server writes every event, hint, mistake, and operator action to `logs/session_*.jsonl`.

### Robot client — `robot/reachy_client.py`

A single 30 Hz loop calls the Reachy Mini SDK's `set_target()` with a head pose and two antenna angles. Each cycle blends gaze, breathing, mood, talking motion, the CPR head-bob, and short gesture overlays, so motions never fight each other. A safety guard limits head lift, pitch, and roll and checks that each pose is reachable. Gaze targets are head angles measured in advance for our table layout (`config.json → robot.station_gaze_deg`); the robot does not use its camera.

Speech arrives as text. The client synthesizes each line with ElevenLabs, caches the audio, and plays it through the SDK. If the cloud voice fails, it falls back to `espeak-ng`, and the dashboard can instead speak the lines with the laptop's text-to-speech.

### Questions — `game/education.py`

When a student says "Hey H3", the robot client records from Reachy's microphone and transcribes the clip with ElevenLabs Scribe. The server answers with Llama 3.2 through Ollama, grounded in `education/curriculum.json` and Alex's current story, and trims the answer to two sentences. Time-critical feedback never waits on the language model.

### Sensor node — `pi/sensor_node.py`

The node reads all five sensors on one I²C chain with direct `smbus2` drivers. Calibration values are saved to `pi/pi_calibration.json`.

## Level of autonomy

The system is semi-autonomous.

- **Autonomous:** detecting each procedure and mistake, the health model, the clocks and endings, choosing Alex's three problems, choosing when and which hint to give, explaining wrong stations, all robot motion, choosing each scripted line, and answering questions.
- **Wizard-of-Oz:** starting and pausing the game, confirming the EpiPen injection and the splinter removal, marking a station done if a sensor fails, rescuing a game, and switching the voice output. The operator never chooses the robot's words, and every operator action is logged.

## Game flow

![Game finite-state machine](figures/fig4_game_fsm.png)
