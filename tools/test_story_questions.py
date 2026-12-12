#!/usr/bin/env python3
"""Mid-game questions about Alex are answered from the running story, in two sentences."""
from __future__ import annotations

import unittest
from types import SimpleNamespace

from game import scenarios as scen
from game.education import story_answer
from game.engine import GameEngine


def story(ids, completed=(), phase="ACTIVE"):
    e = SimpleNamespace(story_mode=True, scenarios=[scen.BY_ID[i] for i in ids], phase=phase,
                        paused=True, completed=list(completed), wrong_stations=[])
    return GameEngine.story_context(e)


class StoryQuestionTests(unittest.TestCase):
    def test_symptoms_list_every_untreated_problem_most_urgent_first(self):
        a = story_answer("Um, what is Alex's symptoms again?", story(("flu", "treehouse", "collapse"), ["splinter"]))
        self.assertTrue(a.startswith("Alex still has 2 problems to treat: Alex is not breathing"), a)
        self.assertIn("mouth is dry", a)
        self.assertNotIn("palm", a)                       # treated: not listed
        self.assertNotIn("CPR", a)                        # never gives the station away
        self.assertEqual(a.count(". ") + a.count("? "), 1, a)   # two sentences

    def test_what_next_gives_the_hint_not_the_station(self):
        a = story_answer("What should we do next?", story(("flu", "treehouse", "collapse")))
        self.assertEqual(a, "The most urgent problem is that Alex is not breathing and nobody can feel a pulse. "
                            "Which station keeps blood moving?")

    def test_everything_treated(self):
        self.assertIn("treated", story_answer("What's wrong with Alex?", story(("flu", "dock", "bee"),
                                                                              ["fluids", "splinter", "epipen"])))

    def test_why_questions_and_no_game_go_to_the_model(self):
        st = story(("flu", "treehouse", "collapse"))
        self.assertIsNone(story_answer("Why is Alex so weak?", st))
        self.assertIsNone(story_answer("What is glaucoma?", st))
        self.assertIsNone(story_answer("What's wrong with Alex?", None))
        self.assertIsNone(story(("flu",), phase="IDLE"))


if __name__ == "__main__":
    unittest.main()
