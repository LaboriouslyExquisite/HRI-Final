"""Recompute the post-game survey results reported in Section V (Table III).

Usage:  python analyze.py            (reads responses.csv in this folder)

RoSAS items are rated 1-7; the two learning items are rated 1-5.
A blank cell is a rating the student left empty; it is excluded.
"""
import csv
import statistics as st
from pathlib import Path

from scipy.stats import wilcoxon

ROSAS = {
    "warmth": ["feeling", "happy", "compassionate", "social", "emotional", "organic"],
    "competence": ["knowledgeable", "reliable", "competent", "responsive", "capable", "interactive"],
    "discomfort": ["dangerous", "awkward", "aggressive", "strange", "awful", "scary"],
}
LEARNING = {
    "understand_procedures": "I understand how CPR, wound care, and EpiPens help the body.",
    "know_emergency": "I would know what to do in a medical emergency.",
}

rows = list(csv.DictReader(open(Path(__file__).with_name("responses.csv"))))


def val(row, key):
    return float(row[key]) if row[key].strip() else None


print(f"n = {len(rows)} students\n")
print("RoSAS dimensions (1-7): mean of each student's item average")
for dim, items in ROSAS.items():
    scores = [st.mean([v for k in items if (v := val(r, k)) is not None]) for r in rows]
    print(f"  {dim:11s} M = {st.mean(scores):.2f}  SD = {st.stdev(scores):.2f}  "
          f"range = {min(scores):.2f}-{max(scores):.2f}")

print("\nRoSAS items, highest to lowest")
item_means = {}
for items in ROSAS.values():
    for k in items:
        xs = [v for r in rows if (v := val(r, k)) is not None]
        item_means[k] = (st.mean(xs), len(xs))
for k, (m, n) in sorted(item_means.items(), key=lambda kv: -kv[1][0]):
    print(f"  {k:14s} M = {m:.2f}  (n = {n})")

print("\nLearning items (1-5), one-sided Wilcoxon signed-rank test against neutral (3)")
for k, text in LEARNING.items():
    xs = [val(r, k) for r in rows]
    p = wilcoxon([x - 3 for x in xs], alternative="greater").pvalue
    agree = sum(x >= 4 for x in xs)
    print(f"  {text}\n    M = {st.mean(xs):.2f}  SD = {st.stdev(xs):.2f}  median = {st.median(xs):g}  "
          f"agree = {agree}/{len(xs)}  p = {p:.2f}")
