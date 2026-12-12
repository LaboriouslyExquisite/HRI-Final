#!/usr/bin/env python3
"""Focused tests for curriculum retrieval and unsupported-question behavior."""
from __future__ import annotations

import asyncio
import os
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

from game import server
from game.education import CurriculumAssistant


ROOT = Path(__file__).resolve().parent.parent


class CurriculumAssistantTests(unittest.TestCase):
    def setUp(self):
        self.assistant = CurriculumAssistant(ROOT / "education" / "curriculum.json")

    def test_uses_ollama_defaults_when_environment_is_unset(self):
        with patch.dict(os.environ, {}, clear=True):
            assistant = CurriculumAssistant(ROOT / "education" / "curriculum.json")
        self.assertEqual(assistant.base_url, "http://localhost:11434/v1")
        self.assertEqual(assistant.model, "llama3.2:latest")

    def test_homeostasis_question_retrieves_the_middle_school_standard(self):
        chunks = self.assistant.retrieve("How do body systems maintain homeostasis?")
        self.assertIn("MS-LS1-3", [chunk["reference"] for chunk in chunks])

    def test_cpr_context_retrieves_the_aha_reference(self):
        chunks = self.assistant.retrieve("Give me a science hint.", station="cpr")
        self.assertIn("CPR and ECC Guidelines", [chunk["reference"] for chunk in chunks])

    def test_every_procedure_retrieves_a_body_system_concept(self):
        for station in ("cpr", "wound", "fluids", "epipen", "splinter"):
            with self.subTest(station=station):
                chunks = self.assistant.retrieve("Give me a science hint.", station=station)
                self.assertIn("MS-LS1-3", [chunk["reference"] for chunk in chunks])

    def test_answer_sends_retrieved_context_to_ollama_client(self):
        client = MagicMock()
        client.__enter__.return_value.chat.completions.create.return_value.choices[
            0
        ].message.content = "Body systems work together to maintain homeostasis. [1]"
        with patch("openai.OpenAI", return_value=client) as openai_client:
            result = asyncio.run(
                self.assistant.answer("How do body systems maintain homeostasis?")
            )

        self.assertEqual(
            result["sources"][0]["title"], "New York State P-12 Science Learning Standards"
        )
        self.assertIn("MS-LS1-3", result["references"][0]["reference"])
        request = openai_client.return_value.__enter__.return_value.chat.completions.create.call_args
        self.assertIn("Retrieved curriculum excerpts", request.kwargs["messages"][1]["content"])
        self.assertIn("Do not use outside knowledge", request.kwargs["messages"][0]["content"])

    def test_unmatched_question_does_not_call_ollama(self):
        result = asyncio.run(self.assistant.answer("What is quantum entanglement?"))
        self.assertEqual(result["sources"], [])
        self.assertIn("couldn't find a supporting passage", result["answer"])

    def test_disconnected_robot_falls_back_to_dashboard_speech(self):
        answer = {"answer": "A supported answer.", "sources": [], "references": []}
        with (
            patch.object(server.education, "answer", new=AsyncMock(return_value=answer)),
            patch.object(server.engine, "robot_connected", False),
            patch.object(server.engine, "speech_output", "robot"),
            patch("game.server.to_robot", new_callable=AsyncMock) as to_robot,
            TestClient(server.app) as client,
        ):
            response = client.post("/api/education/ask", json={"question": "Why?"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["speaker"], "dashboard")
        to_robot.assert_not_awaited()

    def test_connected_robot_is_exclusive_education_speaker(self):
        answer = {"answer": "A supported answer.", "sources": [], "references": []}
        with (
            patch.object(server.education, "answer", new=AsyncMock(return_value=answer)),
            patch.object(server.engine, "robot_connected", True),
            patch.object(server.engine, "robot_info", {"tts": "espeak-ng"}),
            patch.object(server.engine, "speech_output", "both"),
            patch.object(server.engine, "speaking", return_value=True),
            patch.object(server.engine, "log") as speech_log,
            patch("game.server.to_robot", new_callable=AsyncMock) as to_robot,
            TestClient(server.app) as client,
        ):
            response = client.post("/api/education/ask", json={"question": "Why?"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["speaker"], "robot")
        message = to_robot.await_args.args[0]
        self.assertEqual(message["type"], "say")
        self.assertEqual(message["speaker"], "robot")
        self.assertEqual(message["text"], answer["answer"])
        speech_log.assert_called_once_with(
            "education_speech",
            id="education",
            speaker="robot",
            characters=len(answer["answer"]),
        )


if __name__ == "__main__":
    unittest.main()
