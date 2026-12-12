"""Recompute the post-game survey results reported in Section V (Tables III and IV).

Usage:  python analyze.py            (reads responses.csv in this folder)

RoSAS words are rated 1-7; the two learning items are rated 1-5.
A blank cell is a rating the student left empty; it is excluded.
We analyze each RoSAS word on its own rather than averaging the words into
RoSAS's warmth, competence, and discomfort subscales.
"""
import csv
import statistics as st
from pathlib import Path

from scipy.stats import wilcoxon

ROSAS_WORDS = ["interactive", "happy", "responsive", "knowledgeable", "capable", "compassionate",
               "social", "competent", "reliable", "organic", "feeling", "awkward", "strange",
               "scary", "emotional", "aggressive", "dangerous", "awful"]
LEARNING = {
    "understand_procedures": "I understand how CPR, wound care, and EpiPens help the body.",
    "know_emergency": "I would know what to do in a medical emergency.",
}

rows = list(csv.DictReader(open(Path(__file__).with_name("responses.csv"))))


def ratings(key):
    return [int(r[key]) for r in rows if r[key].strip()]


def describe(xs):
    return f"M = {st.mean(xs):.2f}  SD = {st.stdev(xs):.2f}  range = {min(xs)}-{max(xs)}  n = {len(xs)}"


print(f"n = {len(rows)} students\n")
print("Table III. RoSAS words (1-7), highest to lowest mean")
for word in sorted(ROSAS_WORDS, key=lambda w: -st.mean(ratings(w))):   # stable sort keeps table order on ties
    print(f"  {word:14s} {describe(ratings(word))}")

print("\nTable IV. Learning items (1-5)")
for key, text in LEARNING.items():
    xs = ratings(key)
    agree = sum(x >= 4 for x in xs)
    p = wilcoxon([x - 3 for x in xs], alternative="greater").pvalue
    print(f"  {text}\n    {describe(xs)}  median = {st.median(xs):g}  agree (4-5) = {agree}/{len(xs)}")
    print(f"    one-sided Wilcoxon signed-rank test against neutral (3): p = {p:.2f}")
