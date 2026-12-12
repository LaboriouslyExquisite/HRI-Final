"""Retrieval-grounded educational answers backed by the local curriculum corpus."""

from __future__ import annotations

import asyncio
import json
import os
import re
from pathlib import Path


_TOKEN = re.compile(r"[a-z0-9]+")
_STOPWORDS = {
    "a", "about", "an", "and", "are", "as", "at", "be", "can", "do", "does",
    "for", "from", "how", "i", "in", "is", "it", "me", "of", "on", "or",
    "the", "this", "to", "what", "why", "with", "you",
}

SYSTEM_PROMPT = """You are Reachy Mini, an educational science tutor for students in grades 7-8.
Your answer is spoken aloud by a robot, so keep it SHORT: at most 2 sentences and under 40 words.
Plain spoken sentences only: no lists, headings, markdown or quotes, and no lead-in like
"According to" or "Let me explain". Say only facts stated in the retrieved curriculum excerpts
below, and cite them with their [number] labels at the end of a sentence. Do not add analogies,
examples or details that are not in the excerpts. Do not use outside knowledge to fill gaps. Never provide medical advice, diagnoses, treatment steps, drug or dosage guidance,
or real-world emergency instructions. The game is a simulation; its props, scores, thresholds,
and scripted actions are not clinical recommendations. If the excerpts do not support an answer,
say that the curriculum does not provide enough information and refer the student to a teacher
or trusted adult for real-world medical questions."""


GENERAL_SCIENCE_PROMPT = """You are Reachy Mini, a science tutor for grades 7–8.
Answer classroom questions across biology, chemistry, physics, Earth science, and
astronomy, including questions unrelated to the current game station. Use relevant
curriculum excerpts when available and cite their bracketed numbers. For material
outside those excerpts, explain established science without inventing citations.
Explain human biology and health concepts directly. For example, explain that
anaphylactic shock happens when a severe allergic reaction causes blood pressure to
fall so low that organs get too little blood. Give the classroom explanation even
when the topic is medical. Avoid personalized diagnoses, treatment or dosage
instructions, and actionable instructions for dangerous experiments or harmful
agents. Answer in exactly two complete, short sentences in plain language (about 35 words in
total): the first answers the question directly, the second adds the key reason or detail.
Never stop mid-sentence, and say when unsure."""


_SENTENCE_END = re.compile(r"(?<=[.!?])(?:\s*\[\d+(?:\s*,\s*\d+)*\])*(?=\s+[A-Z\"]|\s*$)")


def two_sentences(answer: str) -> str:
    """At most two whole sentences; a trailing unfinished fragment (cut off by the token cap) is dropped."""
    text = re.sub(r"\s+", " ", answer).strip()
    sentences, start = [], 0
    for m in _SENTENCE_END.finditer(text):
        if re.search(r"\b(?:Dr|Mr|Mrs|Ms|St|vs|e\.g|i\.e|etc)\.$", text[start:m.end()]):
            continue                        # "Dr. Smith" is not the end of a sentence
        sentences.append(text[start:m.end()].strip())
        start = m.end()
        if len(sentences) == 2:
            break
    if not sentences:                       # no finished sentence at all: close the fragment
        return text.rstrip(",;:- ") + "."
    return " ".join(sentences)


GAME_STORY_PROMPT = """
A rescue game is running right now. The students are treating a pretend patient, Alex, on a
practice dummy. If the question is about Alex, "the patient", "him", "her", "why is he here",
symptoms, what is wrong, or what to do next, answer ONLY from the GAME STORY below: repeat
Alex's real symptoms from the story, and never invent symptoms, causes or events that are not in it.
Call the patient Alex (not he or she). For a problem that STILL NEEDS TREATMENT, describe its
symptoms and you may give its hint, but do not name the station or the treatment. For a TREATED
problem you may explain it using its explanation. If several problems still need treatment, mention
each one briefly. Questions that are not about Alex or the game get a normal science answer."""


# Questions about Alex's state are answered straight from the story (a small model drops problems
# or gives away the station); "why" questions still go to the model with the story as context.
_ASKS_STATUS = re.compile(
    r"symptom|what(?:'s| is) wrong|wrong with|what happened|why(?:'s| is) (?:he|she|alex|they) here|"
    r"what (?:does|did) (?:he|she|alex) have|alex'?s? (?:problems?|condition)|what(?:'s| is) (?:the )?(?:matter|problem)")
_ASKS_NEXT = re.compile(
    r"what (?:should|do|can) we do|what(?:'s| is) next|do next|which station|what now|"
    r"how (?:do|can) we (?:help|save)|help (?:him|her|alex)|save (?:him|her|alex)")


def _symptoms(s: dict) -> str:
    """The symptom half of a scenario's event (the second sentence), without the final period."""
    parts = re.split(r"(?<=[.!?])\s+", s["event"].strip())
    text = (parts[-1] if len(parts) > 1 else parts[0]).rstrip(".!")
    return re.sub(r"^Now\s+", "", text)


def _hint_question(s: dict) -> str:
    """The question half of a scenario's clue: "Which station keeps blood moving?"."""
    parts = re.split(r"(?<=[.!?])\s+", s["clue"].strip())
    return parts[-1]


def _lc(text: str) -> str:
    """Lower-case the first letter for mid-sentence use, but keep the name Alex."""
    return text if text.startswith(("Alex", "I ")) else text[:1].lower() + text[1:]


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else "; ".join(items[:-1]) + "; and " + items[-1]


def story_answer(question: str, story: dict | None) -> str | None:
    """Two-sentence answer from Alex's story for status / what-next questions, else None."""
    if not story:
        return None
    q = question.lower()
    status, nxt = bool(_ASKS_STATUS.search(q)), bool(_ASKS_NEXT.search(q))
    if not (status or nxt):
        return None
    todo = story.get("todo") or []
    if not todo:
        return "All of Alex's problems are treated, great work, team! Ask me why any of them happened."
    first = todo[0]
    if nxt and not status:
        return (f"The most urgent problem is that {_lc(_symptoms(first))}. "
                f"{_hint_question(first)}")
    n = len(todo)
    lead = f"Alex still has {n} problem{'s' if n > 1 else ''} to treat: " if story.get("done") else \
           f"Alex has {n} problem{'s' if n > 1 else ''}: "
    return lead + _join([_lc(_symptoms(s)) for s in todo]) + ". " + \
        (f"Start with the most urgent one: {_lc(_hint_question(first))}"
         if n > 1 else _hint_question(first))


class EducationServiceError(RuntimeError):
    """An explicit, user-displayable failure while contacting the configured Ollama service."""


class CurriculumAssistant:
    allow_general_science = False

    def __init__(self, corpus_path: Path):
        corpus = json.loads(corpus_path.read_text(encoding="utf-8"))
        self.sources = corpus["sources"]
        self.chunks = corpus["chunks"]
        self.source_by_id = {source["id"]: source for source in self.sources}
        self.base_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1")
        self.model = os.getenv("OLLAMA_MODEL", "llama3.2:latest")

    def keep_warm(self) -> bool:
        """Load the model in Ollama and keep it loaded for 30 min.

        Ollama unloads an idle model after 5 minutes; reloading adds ~1 s to the next answer.
        Uses Ollama's native /api/generate (no prompt = load only). Failures are ignored:
        the Learn tab reports Ollama errors when a question is actually asked.
        """
        import urllib.request
        native = self.base_url.rstrip("/").removesuffix("/v1")
        body = json.dumps({"model": self.model, "keep_alive": "30m"}).encode()
        req = urllib.request.Request(f"{native}/api/generate", data=body,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                r.read()
            return True
        except Exception:
            return False

    def retrieve(self, question: str, station: str | None = None, limit: int = 4) -> list[dict]:
        terms = {term for term in _TOKEN.findall(question.lower()) if term not in _STOPWORDS}
        ranked: list[tuple[float, dict]] = []
        for chunk in self.chunks:
            searchable = " ".join((chunk["text"], chunk["reference"], *chunk["stations"])).lower()
            overlap = len(terms & set(_TOKEN.findall(searchable)))
            station_match = station is not None and station in chunk["stations"]
            score = overlap + (2.0 if station_match else 0.0)
            if score:
                ranked.append((score, chunk))
        ranked.sort(key=lambda item: (-item[0], item[1]["id"]))
        return [chunk for _, chunk in ranked[:limit]]

    async def answer(self, question: str, station: str | None = None, story: str | None = None) -> dict:
        fixed = story_answer(question, story)
        if fixed:
            return {"answer": fixed, "sources": [], "references": []}
        story = story["text"] if isinstance(story, dict) else story
        excerpts = self.retrieve(question, station)
        if self.allow_general_science:
            normalized = question.lower().strip().rstrip("?.!")
            term = re.sub(r"^(?:what is|what's|explain|define|tell me about)\s+", "", normalized)
            for chunk in excerpts:
                if not story and term in chunk.get("definition_terms", ()):
                    return self._cited_answer(chunk["text"] + " [1]", [chunk])
            answer = await asyncio.to_thread(self._complete, question, station, excerpts, story)
            answer = re.sub(
                r"\s*\[(\d+(?:\s*,\s*\d+)*)\]",
                lambda match: match[0] if all(
                    1 <= int(number) <= len(excerpts) for number in match[1].split(",")
                ) else "",
                answer,
            )
            answer = re.sub(r"\s*\[(?!\d+(?:\s*,\s*\d+)*\])[^\]]*\]", "", answer)
            answer = two_sentences(answer)
            labels = re.findall(r"\[(\d+(?:\s*,\s*\d+)*)\]", answer)
            cited = {int(number) for label in labels for number in label.split(",")}
            return self._cited_answer(answer, [
                chunk for index, chunk in enumerate(excerpts, 1) if index in cited
            ])
        if not excerpts:
            return {
                "answer": (
                    "I couldn't find a supporting passage in the curriculum sources for that "
                    "question. A teacher or trusted adult can help you find a reliable source."
                ),
                "sources": [],
                "references": [],
            }

        answer = await asyncio.to_thread(self._complete, question, station, excerpts)
        source_ids = list(dict.fromkeys(chunk["source"] for chunk in excerpts))
        references = [
            {"source": self.source_by_id[chunk["source"]]["title"], "reference": chunk["reference"]}
            for chunk in excerpts
        ]
        return {
            "answer": answer,
            "sources": [self.source_by_id[source_id] for source_id in source_ids],
            "references": references,
        }

    def _cited_answer(self, answer: str, chunks: list[dict]) -> dict:
        sources = {chunk["source"]: self.source_by_id[chunk["source"]] for chunk in chunks}
        return {
            "answer": answer,
            "sources": list(sources.values()),
            "references": [
                {"source": sources[chunk["source"]]["title"], "reference": chunk["reference"]}
                for chunk in chunks
            ],
        }

    def _complete(self, question: str, station: str | None, excerpts: list[dict],
                  story: str | None = None) -> str:
        try:
            from openai import OpenAI, OpenAIError
        except ImportError as exc:
            raise EducationServiceError(
                "The OpenAI-compatible client is missing. Install the project requirements "
                "in the game server's Python environment."
            ) from exc

        context = "\n".join(
            f"[{index}] {chunk['reference']} ({self.source_by_id[chunk['source']]['title']}): {chunk['text']}"
            for index, chunk in enumerate(excerpts, start=1)
        )
        current_procedure = station or "none"
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    f"Current game procedure: {current_procedure}\n"
                    f"Retrieved curriculum excerpts:\n{context}\n\n"
                    f"Student question: {question}"
                ),
            },
        ]
        if self.allow_general_science:
            messages[0]["content"] = GENERAL_SCIENCE_PROMPT
            if excerpts:
                messages[1]["content"] += "\nCite an excerpt by number only if it supports your answer."
            if story:
                messages[0]["content"] += GAME_STORY_PROMPT
                messages[1]["content"] = (
                    f"GAME STORY:\n{story}\n\n" + messages[1]["content"] +
                    "\n\nRules for this answer: if the question is about Alex or the game, use only the GAME STORY; "
                    "say \"Alex\" instead of he, him, she or her; do not say which station, device or "
                    "treatment to use (no CPR, IV, fluids, EpiPen, tweezers or gauze) for a problem that still "
                    "needs treatment: give its hint question instead. Two complete sentences.")
        try:
            with OpenAI(base_url=self.base_url, api_key="ollama", timeout=35.0) as client:
                response = client.chat.completions.create(
                    model=self.model, messages=messages,
                    temperature=0.2,   # stick to the excerpts instead of improvising
                    max_tokens=220,    # room for two whole sentences + citations; two_sentences() trims
                )
        except OpenAIError as exc:
            raise EducationServiceError(
                f"Could not get an answer from Ollama at {self.base_url}: {exc}"
            ) from exc

        answer = response.choices[0].message.content
        if not answer or not answer.strip():
            raise EducationServiceError("Ollama returned an empty answer.")
        return answer.strip()
