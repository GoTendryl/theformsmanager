# Accuracy checks

```bash
python evals/run.py                       # score every public form against the baseline
python evals/run.py -v fw9 fw7            # list the mistakes on some forms
python evals/run.py --save-baseline       # accept the current scores
python evals/end_to_end.py scan f9465     # fill a form with sample answers, offline
python evals/clean.py                     # delete generated files
```

**Reading the scores.** `found` counts real blanks located, `extra` counts reported blanks the PDF
does not declare (often real signature or date lines), and `labels` counts labels that agree with the
form's screen-reader text. `run.py` fails if any page scores worse than `baseline.json`.

**Look at the pictures too.** `end_to_end.py` accepts `scan`, `flat` or `native` and saves filled and
preview images in `out/`. Overlapping or misplaced answers show up there, not in the scores.

**Cached results.** Detector and OCR output is kept in `out/` so labeling changes are quick to test.
Run `clean.py` first after changing detection, OCR or dependencies.

**Forms**

- `forms/public/`: blank IRS forms, saved here because the IRS replaces files at the same address.
- `forms/private/`: your own forms. Create it if needed. Git ignores it; never put these in `public/`.

Forms without built-in fields cannot be scored. Check them with `forms detect --preview`.
