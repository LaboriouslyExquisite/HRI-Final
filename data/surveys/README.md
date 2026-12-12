# Post-game survey data

Ten students (P01–P10) completed a paper survey after playing one game at the course's K-12 event. The survey was anonymous; each form carries only a participant number.

| File | Content |
|---|---|
| `responses.csv` | Every rating from every form, one row per student |
| `scans/` | Photographs of both pages of each completed form |
| `analyze.py` | Recomputes the descriptive statistics and tests reported in Section V of our report |
| `results.txt` | Output of `analyze.py` |

## Measures

**Robotic Social Attributes Scale (RoSAS).** Students rated how well each of 18 words describes the robot, from 1 (not at all) to 7 (very much so). The words form three dimensions (Carpinella et al., HRI 2017):

| Dimension | Items (column names in `responses.csv`) |
|---|---|
| Warmth | feeling, happy, compassionate, social, emotional, organic |
| Competence | knowledgeable, reliable, competent, responsive, capable, interactive |
| Discomfort | dangerous, awkward, aggressive, strange, awful, scary |

**Learning items.** Students rated two statements from 1 (strongly disagree) to 5 (strongly agree):

| Column | Statement |
|---|---|
| `understand_procedures` | I understand how CPR, wound care, and EpiPens help the body. |
| `know_emergency` | I would know what to do in a medical emergency. |

## Coding rules

- Two team members transcribed the forms together, and `responses.csv` follows their transcription, which is the one our report uses.
- A blank cell means the student left that row empty. Two ratings are blank: P02 *competent* (the student wrote "?") and P03 *organic*. Blank ratings are excluded from that student's dimension average.
- Where a student marked two boxes in one row, we used the darker, final mark (P02 *feeling*, P09 *capable*).
- Each dimension score is the mean of a student's available items in that dimension. We report the mean and standard deviation of those scores across students.

## Reproduce the results

```bash
pip install scipy
python analyze.py
```

The script reports each RoSAS dimension (mean, SD, range), every RoSAS item from highest to lowest, and, for each learning item, the mean, SD, median, the number of students who agreed (4 or 5), and a one-sided Wilcoxon signed-rank test against the neutral midpoint (3).
