#!/usr/bin/env python3
"""Hands-free "Hey H3" listening: trigger-phrase parsing and the voice-activity detector."""
from __future__ import annotations

import time
import unittest
from unittest.mock import MagicMock

import numpy as np

from robot.reachy_client import Listener, split_wake


class WakePhraseTests(unittest.TestCase):
    def test_scribe_spellings_of_hey_h3_with_question(self):
        for text in ("Hey H3, why do we press on a wound?", "Hey H3. Why do we press on a wound?",
                     "hey h three why do we press on a wound?", "Hey Age three, why do we press on a wound?",
                     "Um, hey H-3, why do we press on a wound?", "Doctor H3 why do we press on a wound?"):
            self.assertEqual(split_wake(text), (True, "Why do we press on a wound?"), text)

    def test_bare_trigger_has_no_question(self):
        for text in ("Hey H3", "Hey H three.", "HH3", "Hey Age three!"):
            self.assertEqual(split_wake(text), (True, ""), text)

    def test_noisy_room_mishearings(self):
        # real Scribe output from a noisy classroom (2026-11-29)
        self.assertEqual(split_wake("Page three. What is glaucoma?"), (True, "What is glaucoma?"))
        self.assertEqual(split_wake("Okay Yeah. Hey, H3 How do body systems work?"), (True, "How do body systems work?"))
        for text in ("Page three", "So page three", "Hey, Richie", "Hey Reachy"):
            self.assertEqual(split_wake(text), (True, ""), text)
        for text in ("we read page three of the book", "I'm bad luck for Ricci every time"):
            self.assertFalse(split_wake(text)[0], text)

    def test_other_speech_is_ignored(self):
        for text in ("Why do we press on a wound?", "Hey there, how are you?", "I have three", "Hey Sam"):
            self.assertFalse(split_wake(text)[0], text)


class VoiceActivityTests(unittest.TestCase):
    RATE = 16000

    def run_loop(self, chunks, busy=lambda: False):
        mini = MagicMock()
        mini.media.get_input_audio_samplerate.return_value = self.RATE
        feed = list(chunks)
        mini.media.get_audio_sample.side_effect = lambda: feed.pop(0) if feed else None
        heard = []
        listener = Listener(mini)
        listener.start_auto(busy, heard.append)
        deadline = time.monotonic() + 3
        while feed and time.monotonic() < deadline:
            time.sleep(0.01)
        time.sleep(0.05)
        listener.stop_auto()
        time.sleep(0.05)
        return heard

    def block(self, seconds, amp):
        n = int(self.RATE * 0.02)   # 20 ms chunks, 2 channels like the robot mic
        rng = np.random.default_rng(0)
        return [(rng.standard_normal((n, 2)) * amp).astype(np.float32) for _ in range(int(seconds / 0.02))]

    def test_speech_between_silences_is_one_utterance(self):
        heard = self.run_loop(self.block(1.0, 0.002) + self.block(1.2, 0.1) + self.block(1.2, 0.002))
        self.assertEqual(len(heard), 1)
        self.assertTrue(heard[0].startswith(b"RIFF"))

    def test_short_click_is_ignored(self):
        self.assertEqual(self.run_loop(self.block(1.0, 0.002) + self.block(0.2, 0.1) + self.block(1.2, 0.002)), [])

    def test_nothing_is_heard_while_busy(self):
        self.assertEqual(self.run_loop(self.block(1.0, 0.002) + self.block(1.2, 0.1) + self.block(1.2, 0.002),
                                       busy=lambda: True), [])


if __name__ == "__main__":
    unittest.main()
