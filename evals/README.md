# Accuracy checks

```bash
python evals/run.py                       # score every public form against the baseline
python evals/run.py -v fw9 fw7            # list the mistakes on some forms
python evals/run.py --save-baseline       # accept the current scores
python evals/end_to_end.py scan f9465     # fill a form with sample answers, offline
python evals/extract.py BLANK SCHEMA OUT  # fill copies, read them back, and compare
python evals/clean.py                     # delete generated files
```

**Reading the scores.** `found` counts real blanks located, `extra` counts reported blanks the PDF
does not declare (often real signature or date lines), and `labels` counts labels that agree with the
form's screen-reader text. `run.py` fails if any page scores worse than `baseline.json`.

**Look at the pictures too.** `end_to_end.py` accepts `scan`, `flat` or `native` and saves filled and
preview images in `out/`. Overlapping or misplaced answers show up there, not in the scores.

**Reading completed forms.** `extract.py` puts a different made-up value in every blank, so a value
read from the wrong blank is noticed, and saves the answers next to each copy. It reads every copy as
a digital PDF and as four simulated scans: `mild`, `skewed` (up to 3 degrees, moved and resized),
`low` (150 dpi) and `poor` (100 dpi). Tune on `--set tune` and `--set loose`. Run the `held` sets
only to judge a finished change, and then add a new one, because a set that was looked at is used up.
The row to watch is `text wrong, not flagged`. `--hints` takes a JSON file saying what kind of value
a blank holds, such as `{"f4": {"kind": "date"}}`. Keep `OUT` in a folder that git ignores.

**Cached results.** Detector and OCR output is kept in `out/` so labeling changes are quick to test.
Run `clean.py` first after changing detection, OCR or dependencies.

**Forms**

- `forms/public/`: blank IRS forms, saved here because the IRS replaces files at the same address.
- `forms/private/`: your own forms. Create it if needed. Git ignores it; never put these in `public/`.

Forms without built-in fields cannot be scored. Check them with `forms detect --preview`.
