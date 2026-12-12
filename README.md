# Dr. H3-A1TH: Operation Room Rescue

<img src="docs/figures/fig1a_reachy_dr_h3a1th.jpg" alt="Reachy Mini dressed as Dr. H3-A1TH in a white felt lab coat with a red cross" width="260" align="right">

Dr. H3-A1TH is an educational robotic game that teaches middle school students (grades 6–8) life science and first aid. A Reachy Mini robot plays the head surgeon, and a team of three to five students acts as its medical team. In a one-minute practice round, the robot teaches five hands-on procedures on an instrumented patient mannequin. It then tells the story of Alex, a 13-year-old patient whose symptoms point to three problems, and the team has three minutes to work out which stations Alex needs and treat them.

We built the game for INFO 5356 Introduction to Human-Robot Interaction at Cornell Tech (Fall 2026) and evaluated it at the course's K-12 event.

**Team:** Piram Singh, Jane Kalla, Viktor Radev, Wiam Salih

**Video demonstration:** [Google Drive](https://drive.google.com/file/d/1J-QRjc5EoZ5xQp1nIzmj9zFK_ybSkzyE/view?usp=sharing)

<br clear="right">

## Repository contents

| Folder | What it holds |
|---|---|
| [`game/`](game) | Game server: finite-state machine, health model, station evaluators, patient scenarios, and every scripted robot line |
| [`robot/`](robot) | Reachy Mini client: 30 Hz motion loop, speech, sound effects, and microphone input |
| [`pi/`](pi) | Raspberry Pi 5 sensor node for the five props |
| [`dashboard/`](dashboard) | Student patient monitor and operator console (browser) |
| [`education/`](education) | Curriculum passages the language model uses to answer students' questions |
| [`tools/`](tools) | Automated tests that play whole games without a robot |
| [`data/`](data) | Survey responses, scanned forms, analysis script, and example robot logs |
| [`fabrication/`](fabrication) | Laser-cut files, the 3D-printed EpiPen source, and notes on the hand-made parts |
| [`docs/`](docs) | Setup guide, game rules, architecture, and the report figures |

## How the game works

1. **Introduction.** The operator starts the game, and Dr. H3-A1TH greets the team.
2. **Practice round (1:00).** The robot teaches one station at a time: CPR, wound care, IV fluids, EpiPen use, and splinter removal. Students cannot lose in this round.
3. **Alex's story.** The robot describes three problems using only symptoms, for example: "Alex's lips are swelling, there are itchy red bumps, and Alex is wheezing."
4. **Treatment (3:00).** The team chooses and treats the three stations in any order. Each untreated problem drains Alex's health. A completed treatment adds 10 health, and a mistake or a wrong station costs 3. After 15, 30, and 45 seconds without progress, the robot gives a clue, a clearer cue, and then a demonstration.
5. **Debrief.** Every game, won or lost, ends with a short biology explanation of each problem. Students can then say "Hey H3" to ask their own science questions.

The complete rules, the stations, and all ten patient scenarios are in [docs/game.md](docs/game.md).

## System overview

![Control architecture](docs/figures/fig3_architecture.png)

The system runs as three Python programs on one Wi-Fi network:

- **Sensor node (Raspberry Pi 5):** reads the five prop sensors over I²C and streams each event to the server.
- **Game server (FastAPI, on the Reachy Mini):** a reactive layer turns each sensor event into instant feedback. A deliberative finite-state machine tracks health, time, hints, and the game phase.
- **Robot client (on the Reachy Mini):** blends gaze, mood, gestures, and the CPR metronome into 30 Hz pose targets for the head, body, and antenna motors, and plays the robot's speech.

An operator console provides Wizard-of-Oz controls for the two events the props cannot sense reliably: the EpiPen injection and the splinter removal. [docs/architecture.md](docs/architecture.md) describes each layer and its source file.

## Quick start

Requirements: a Reachy Mini Wireless, a Raspberry Pi 5 with the five sensors, and a laptop with a browser, all on the same network.

```bash
# On the Reachy Mini (SSH as pollen@reachy-mini)
git clone https://github.com/LaboriouslyExquisite/HRI-Final.git
cd HRI-Final
cp .env.example .env          # optional: add an ElevenLabs key for the robot's voice
./run_robot.sh                # starts the game server and the robot client

# On the Raspberry Pi 5
cd HRI-Final
./pi/run_pi.sh <REACHY_IP>    # streams the five sensors to the server
```

Then open `http://<REACHY_IP>:8090` (operator console) and `http://<REACHY_IP>:8090/rescue` (student monitor) on the laptop. [docs/setup.md](docs/setup.md) covers installation, calibration, running without the robot, and troubleshooting.

To check the game logic without any hardware:

```bash
pip install -r requirements-laptop.txt
PYTHONPATH=. python tools/test_story.py
```

## Data

- [`data/surveys/`](data/surveys): post-game survey responses from 10 students (RoSAS and two learning items), the scanned forms, and `analyze.py`, which reproduces the descriptive statistics and Wilcoxon tests in our report.
- [`data/robot_logs/`](data/robot_logs): the log format, with two example logs from scripted test games. We did not keep the logs from the K-12 event (see that folder's README).

## Fabrication

[`fabrication/`](fabrication) contains laser-cut SVG files for the CPR heart and the IV bag, a link to the EpiPen model we 3D printed, and notes on the parts we cut by hand from felt.

## Acknowledgments

We built the robot client on the Reachy Mini SDK from Pollen Robotics and Hugging Face. The robot's voice and speech-to-text use ElevenLabs. Students' questions are answered by Llama 3.2 running in Ollama. The EpiPen trainer is adapted from [Thingiverse model 6740411](https://www.thingiverse.com/thing:6740411).
