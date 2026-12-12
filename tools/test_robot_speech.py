#!/usr/bin/env python3
"""Focused tests for Reachy speech synthesis and ALSA playback."""
from __future__ import annotations

import os
import subprocess
import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import MagicMock, patch

from robot.reachy_client import Client, Voice


class RobotSpeechTests(unittest.TestCase):
    def test_espeak_ng_is_preferred_and_alsa_device_defaults_to_plughw(self):
        which = lambda name: f"/usr/bin/{name}" if name in ("espeak-ng", "piper") else None
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.dict("robot.reachy_client.ELEVEN", {"key": ""}),   # ignore a local .env key
            patch("robot.reachy_client.tempfile.mkdtemp", return_value="/tmp/drh3_test"),
            patch("robot.reachy_client.shutil.which", side_effect=which),
            patch("robot.reachy_client.os.path.exists", return_value=True),
        ):
            voice = Voice(object(), voice_model="/tmp/voice.onnx")

        self.assertEqual(voice.engine, "espeak-ng")
        self.assertEqual(voice.alsa_device, "plughw:0,0")

    def test_play_uses_sdk_speaker_when_available(self):
        voice = Voice.__new__(Voice)
        voice.alsa_device = "plughw:0,0"
        voice.mini = MagicMock()
        with patch("robot.reachy_client.subprocess.Popen") as popen:
            self.assertTrue(voice.play("/tmp/line.wav"))
        voice.mini.media.play_sound.assert_called_once_with("/tmp/line.wav")
        popen.assert_not_called()

    def test_listener_records_mic_and_returns_mono_wav(self):
        import io, wave
        import numpy as np
        from robot.reachy_client import Listener
        mini = MagicMock()
        samples = [np.full((1600, 2), 0.2, dtype=np.float32)] * 5 + [None] * 1000
        mini.media.get_audio_sample.side_effect = samples
        mini.media.get_input_audio_samplerate.return_value = 16000
        listener = Listener(mini)
        self.assertTrue(listener.start())
        import time; time.sleep(0.2)
        wav_bytes = listener.stop()
        mini.media.start_recording.assert_called_once()
        mini.media.stop_recording.assert_called_once()
        with wave.open(io.BytesIO(wav_bytes)) as w:
            self.assertEqual((w.getnchannels(), w.getframerate(), w.getnframes()), (1, 16000, 8000))

    def test_listener_ignores_too_short_recordings(self):
        import numpy as np
        from robot.reachy_client import Listener
        mini = MagicMock()
        mini.media.get_audio_sample.side_effect = [np.zeros((800, 2), dtype=np.float32)] + [None] * 1000
        mini.media.get_input_audio_samplerate.return_value = 16000
        listener = Listener(mini)
        listener.start()
        import time; time.sleep(0.1)
        self.assertIsNone(listener.stop())

    def test_play_starts_aplay_on_configured_device_and_logs_command(self):
        voice = Voice.__new__(Voice)
        voice.alsa_device = "plughw:0,0"
        process = MagicMock()
        output = StringIO()
        with (
            patch("robot.reachy_client.subprocess.Popen", return_value=process) as popen,
            patch("robot.reachy_client.threading.Thread") as monitor_thread,
            redirect_stdout(output),
        ):
            self.assertTrue(voice.play("/tmp/line.wav"))

        popen.assert_called_once_with(
            ["aplay", "-D", "plughw:0,0", "/tmp/line.wav"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        monitor_thread.return_value.start.assert_called_once()
        self.assertIn("playback command", output.getvalue())

    def test_aplay_start_failure_is_logged(self):
        voice = Voice.__new__(Voice)
        voice.alsa_device = "plughw:0,0"
        output = StringIO()
        with (
            patch("robot.reachy_client.subprocess.Popen", side_effect=FileNotFoundError("aplay")),
            redirect_stdout(output),
        ):
            self.assertFalse(voice.play("/tmp/line.wav"))

        self.assertIn("playback failed to start", output.getvalue())

    def test_aplay_exit_failure_is_logged(self):
        process = MagicMock()
        process.returncode = 1
        process.communicate.return_value = (None, "Unknown PCM plughw:0,0")
        output = StringIO()
        with redirect_stdout(output):
            Voice._log_playback_result(process, "/tmp/line.wav")

        self.assertIn("aplay failed", output.getvalue())
        self.assertIn("Unknown PCM plughw:0,0", output.getvalue())

    def test_robot_say_command_is_logged_and_uses_talking_animation(self):
        client = Client.__new__(Client)
        client.beh = MagicMock()
        client.voice = MagicMock(engine="espeak-ng")
        client.sfx = MagicMock(until=0.0)   # no sound effect playing
        output = StringIO()
        with (
            patch("robot.reachy_client.threading.Thread") as speech_thread,
            redirect_stdout(output),
        ):
            client.handle({
                "type": "say",
                "id": "education",
                "text": "Hello Reachy",
                "duration": 2,
                "speaker": "robot",
                "gesture": "look",
            })

        self.assertIn("command id=education", output.getvalue())
        client.beh.gesture.assert_called_once_with("look")
        client.beh.talk.assert_called_once_with(2.0)
        speech_thread.return_value.start.assert_called_once()


if __name__ == "__main__":
    unittest.main()
