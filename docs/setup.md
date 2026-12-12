# Setup and running the game

This guide covers the hardware, the software installation on each machine, calibration, and the steps to run a game. All commands assume the repository root as the working directory.

## 1. Hardware

| Part | Role |
|---|---|
| Reachy Mini Wireless | Runs the game server and the robot client; speaks, moves its head, body, and antennas |
| Raspberry Pi 5 | Reads the five prop sensors over one I²C (Qwiic/STEMMA QT) chain |
| SparkFun Qwiic Button (0x6E) | CPR heart: counts compressions; its LED lights while CPR is needed |
| VCNL4040 proximity sensor (0x60) | Wound pad: detects gauze held over the wound |
| Adafruit seesaw rotary encoder (0x36) | IV bag: sets the fluid level |
| LSM6DS3TR-C IMU (0x6A) | EpiPen: measures the pen's angle from vertical |
| MPR121 capacitive touch board (0x5A) | Splinter: copper pads 7 and 10 detect tweezers touching the skin |
| Laptop and a large monitor | Operator console and student patient monitor (browser only) |

The props and their fabrication files are described in [fabrication/](../fabrication).

## 2. Network

All three machines must be on the same network. At Cornell Tech we used the class Wi-Fi (`HRIclass_2G`), where the Reachy Mini was at `192.168.8.122` and the Raspberry Pi at `192.168.8.100`. Replace these addresses with your own.

## 3. Install

### Reachy Mini (game server and robot client)

```bash
ssh pollen@reachy-mini
git clone https://github.com/LaboriouslyExquisite/HRI-Final.git
cd HRI-Final
chmod +x run_robot.sh
```

`run_robot.sh` looks for a Python environment that already has the Reachy Mini SDK. If it cannot find one, point it at the SDK's environment:

```bash
DRH3_PYTHON=/venvs/<name>/bin/python ./run_robot.sh
```

**Robot voice (optional).** Copy `.env.example` to `.env` and add an ElevenLabs API key. The robot then speaks with the custom Dr. H3-A1TH voice and caches each line in `audio_cache/`. `.env` is ignored by git, so copy it to the robot by hand. Without a key, the robot falls back to `espeak-ng` (`sudo apt install espeak-ng`).

**Students' questions (optional).** Spoken questions are transcribed with ElevenLabs Scribe and answered by Llama 3.2 through an OpenAI-compatible Ollama endpoint (`http://localhost:11434/v1` by default). To use an Ollama server on another machine:

```bash
OLLAMA_BASE_URL=http://<ollama-host>:11434/v1 OLLAMA_MODEL=llama3.2:latest ./run_robot.sh
```

The game runs normally without Ollama; only the question-answering feature is unavailable.

### Raspberry Pi 5 (sensor node)

```bash
git clone https://github.com/LaboriouslyExquisite/HRI-Final.git
cd HRI-Final
./pi/run_pi.sh scan        # first run creates .venv and installs smbus2 and websockets
```

The sensor node talks to each sensor directly over I²C with `smbus2`, so no vendor libraries are needed. `scan` should list all five sensors.

### Laptop

The laptop only needs a browser. To run the game server on the laptop instead of the robot, see Section 6.

## 4. Calibrate the props

Run both calibrations once per venue, because lighting and table height affect the readings:

```bash
./pi/run_pi.sh calibrate wound    # follow the prompts: uncovered, then gauze about one inch away
./pi/run_pi.sh calibrate epipen   # hold the pen straight up and down
./pi/run_pi.sh monitor            # live readings to check every prop
```

Both values are saved to `pi/pi_calibration.json`.

Reachy aims its gaze at each station from fixed head angles rather than from its camera. Measure the yaw and pitch of each station for your table layout and set them in `config.json` under `robot.station_gaze_deg`. Positive yaw turns toward the robot's left, and positive pitch looks up.

## 5. Run a game

1. **Reachy Mini:** start the server and the robot client, and leave the terminal open (Ctrl+C stops both):
   ```bash
   ./run_robot.sh
   ```
2. **Raspberry Pi:** stream the sensors to the server:
   ```bash
   ./pi/run_pi.sh <REACHY_IP>
   ```
3. **Laptop:** open the two screens:

   | Screen | URL | Used by |
   |---|---|---|
   | Operator console | `http://<REACHY_IP>:8090` | The operator |
   | Student patient monitor | `http://<REACHY_IP>:8090/rescue` | The students (large monitor) |

   The **server**, **robot**, and **pi** indicators at the top of the operator console should all be green.
4. **Before students arrive:** on the Operator tab, use **Ping robot** and **Say test line**, then press the CPR heart, turn the IV knob, cover the wound, and tilt the EpiPen to confirm that the readings change.
5. **During a game:** press **Start game** after the students agree to play. Hold **EpiPen administered** (key **A**) while a student holds the pen against the thigh, and press **Splinter removed** (key **X**) when the splinter is out. **Mark station done** (key **D**) completes a problem if a sensor fails, and **Rescue** (key **R**) ends the game kindly. Keys **S** and **P** start and pause the game. Every operator action is logged.

**If the cloud voice fails** (for example, on a slow venue network), set **Voice comes from → this dashboard** on the Operator tab. The laptop's built-in text-to-speech then speaks every line through the dashboard. We used this fallback at the K-12 event, where Reachy Mini could not run on the venue network.

## 6. Running without the robot or the props

| Goal | Command |
|---|---|
| Game server and dashboard on a laptop | `./start_laptop.sh` (Mac/Linux) or `powershell -ExecutionPolicy Bypass -File .\start_laptop.ps1` (Windows), then open `http://localhost:8090` |
| Connect the robot to a laptop server | `./run_robot.sh robot --server ws://<LAPTOP_IP>:8090/ws/robot` |
| Connect the Pi to a laptop server | `./pi/run_pi.sh <LAPTOP_IP>` |
| Play without props | Use the **Virtual Sensors** tab, which sends the same events as the Pi |
| See what the robot would do, without a robot | `python robot/reachy_client.py --dry-run` |
| Test the story-mode game logic | `PYTHONPATH=. python tools/test_story.py` |

## 7. Troubleshooting

| Symptom | Fix |
|---|---|
| The browser cannot open port 8090 | Check that the laptop is on the same network and that `./run_robot.sh` is running |
| **robot** indicator is grey | Read the errors in the Reachy terminal and rerun `./run_robot.sh` |
| **pi** indicator is grey | Restart `./pi/run_pi.sh <REACHY_IP>`; `ConnectionRefused` means the server is not running yet |
| The robot is silent | Add `.env` with `ELEVENLABS_API_KEY` on the robot, install `espeak-ng`, or switch the voice to the dashboard |
| A prop does not respond | Run `./pi/run_pi.sh monitor` and repeat the calibration in Section 4 |

## 8. Tuning and logs

All game parameters live in `config.json`: phase lengths, health values, hint delays, sensor thresholds, and gaze angles. Every robot line is in `game/script.py`, and the ten patient scenarios are in `game/scenarios.py`. Each game is logged to `logs/session_<date>_<time>.jsonl`; see [data/robot_logs/](../data/robot_logs) for the format.
