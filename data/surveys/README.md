# Post-game survey data

Ten students (P01–P10) completed a paper survey after playing one game at the course's K-12 event. The survey was anonymous; each form carries only a participant number.

| File | Content |
|---|---|
| `responses.csv` | Every rating from every form, one row per student |
| `scans/` | Photographs of both pages of each completed form |
| `analyze.py` | Recomputes Tables III and IV in Section V of our report |
| `results.txt` | Output of `analyze.py` |

## Measures

**Robotic Social Attributes Scale (RoSAS).** Students rated how well each of 18 words describes the robot, from 1 (not at all) to 7 (very much so) (Carpinella et al., HRI 2017). The column names in `responses.csv` are the words: dangerous, awkward, aggressive, feeling, strange, knowledgeable, reliable, happy, compassionate, awful, competent, social, responsive, scary, capable, emotional, interactive, and organic. We analyze each word on its own and do not average the words into RoSAS's warmth, competence, and discomfort subscales.

**Learning items.** Students rated two statements from 1 (strongly disagree) to 5 (strongly agree):

| Column | Statement |
|---|---|
| `understand_procedures` | I understand how CPR, wound care, and EpiPens help the body. |
| `know_emergency` | I would know what to do in a medical emergency. |

## Coding rules

- Two team members transcribed the forms together, and `responses.csv` follows their transcription, which is the one our report uses.
- A blank cell means the student left that row empty. Two ratings are blank: P02 *competent* (the student wrote "?") and P03 *organic*, so those two words have 9 ratings each.
- Where a student marked two boxes in one row, we used the darker, final mark (P02 *feeling*, P09 *capable*).

## Reproduce the results

```bash
pip install scipy
python analyze.py
```

The script prints Table III (each RoSAS word's mean, SD, range, and number of ratings, from highest to lowest mean) and Table IV (the same for each learning item, plus the median and the number of students who agreed with a 4 or 5). It also prints a one-sided Wilcoxon signed-rank test of each learning item against the neutral midpoint (3).
