# Robot logs

The game server writes one JSON-lines file per game to `logs/session_<date>_<time>.jsonl`. Each line is one event with a wall-clock time (`t`), the game clock in seconds (`clock`), the game phase (`phase`), and an event type (`kind`). The log records sensor events, successes, mistakes, wrong stations, hints, health changes, the lines the robot said, questions and answers, and every operator action.

## Logs from the K-12 event

We did not keep the game logs from the K-12 event. The full system ran during pre-event testing at the venue, but once all teams' robots were connected, it could no longer run reliably on the venue network. Reachy Mini therefore did not move during play, so we ran the game from the dashboard, and the laptop's text-to-speech voice spoke Dr. H3-A1TH's lines. All five prop sensors worked throughout the event, and all three teams won with help from the spoken hints. Our evaluation therefore relies on the post-game surveys in [../surveys](../surveys).

## Example logs

To document the format, this folder contains two logs from the automated story-mode test (`tools/test_story.py`). The test drives the game engine directly, without a robot or props, so its timestamps are compressed.

| File | Scenario |
|---|---|
| `example_scripted_game_win.jsonl` | A team that treats all three problems, visits one wrong station, and asks a question mid-game |
| `example_scripted_game_lose.jsonl` | A team that does nothing, so the robot takes over and still gives the debrief |

To produce a log from a real game, run a game as described in [docs/setup.md](../../docs/setup.md); the file appears in `logs/`.
