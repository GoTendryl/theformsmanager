# The Forms Manager

Turns a flat PDF form into a list of questions, collects the answers, and writes them back onto the
original form. It can also read the typed values back out of a completed copy. It works on scans,
digital PDFs and PDFs that are already fillable, and runs entirely on your own computer.

## How it works

```
form.pdf -> detect -> form.schema.json -> ask -> answers.json -> fill -> filled.pdf
```

1. **Detect** finds the blanks, reads the text around them, and works out what each one asks.
2. **Review.** Detection makes mistakes. Compare the numbered preview with the schema and correct the
   schema by hand. You only do this once per form.
3. **Ask**, or have your own program supply the answers as JSON.
4. **Fill** draws the answers over the original page. Anything that does not fit is reported, never
   cut off.

To go the other way, **extract** lines a completed copy up with the blank form and reads whatever was
added to it:

```
completed.pdf + form.pdf + form.schema.json -> extract -> completed.values.json
```

## Setup

Requires Python 3.11 or later.

```bash
git clone https://github.com/GoTendryl/theformsmanager.git
cd theformsmanager
python -m venv .venv
.venv\Scripts\activate          # Linux or macOS: source .venv/bin/activate
pip install --only-binary :all: --no-deps --require-hashes -r requirements/windows-py313.lock
pip install --no-deps --no-build-isolation -e .
```

The lock file was made for Python 3.13 on Windows. Other systems may need a few more packages.

The detector model (125 MB, Apache-2.0) is a separate download, and the program never fetches it for
you. Get [ffdetr-1024.onnx](https://huggingface.co/docspring/ffdetr-onnx/resolve/c3b9239673fc09710f391b97be575aac85e496e1/ffdetr-1024.onnx)
and save it as `.cache/formsmanager/ffdetr-1024.onnx` in your home folder, or set `FORMS_MODEL` to
its location. Its checksum is verified when it loads.

## Usage

```bash
forms detect form.pdf -o form.schema.json --preview preview.pdf
forms ask form.schema.json -o answers.json
forms fill form.pdf form.schema.json answers.json -o filled.pdf
forms extract completed.pdf form.pdf form.schema.json -o completed.values.json
forms serve SCHEMAS BLANKS
```

To use your own interface, `forms questions form.schema.json` prints the questions as JSON. Answers
are a JSON object of question id to value:

```json
{ "f1": "Ada Lovelace", "f7": true, "g1": "f4" }
```

Use text for blanks, true or false for single checkboxes, and the chosen option's id (or a list of
ids) for groups. Each question also has a readable `key`, such as `purchase_price`, which works in place
of its id. For alphabets the built-in font lacks, pass `--font` with a TrueType font.

### Reading completed forms

`extract` works on digital PDFs and scans. Each value has its `key`, the `raw` text, a normalised
`value` (dates as 2027-03-05, money as 1250.00), its page and position, how it was read, a confidence
and a list of `problems`. Its `status` is one of:

| Status | Meaning |
|---|---|
| `read` | A value was found. Check it by eye if `problems` is not empty. |
| `empty` | Nothing was written there. |
| `unreadable` | Something is there, but it could not be read. |
| `conflict` | Two boxes are marked where one is allowed, or two copies of a page differ. |
| `page_missing` | The page is not in the file, or was not accepted as part of this form. |

Pages are recognised by their print and by the form code and revision in the footer. Pages that are
missing, repeated, out of order, or from another form or revision are listed under `pages` and
`form`. Writing outside every mapped blank is listed under `unmapped`, because it may change what the
form says. ID lines added by signing services are listed under each page's `stamps`. Signatures are
reported only as present or absent.

### Import app

`forms serve` opens an app in the browser where you drop completed PDFs. It recognises the form, reads
the copy, and shows each value beside the page, with the doubtful ones first. There you approve or
correct them, and then approve the form. Build it once with Flutter: see [app](./app/README.md). It answers
only to this computer. Imported copies are saved unencrypted in `work/imports/` until you delete them in
the app.

The saved JSON is that of `extract`, plus `approved` (when the form was approved, or null) and a `review`
for each value: `approved`, `corrected`, or null if nobody looked at it by itself. A corrected value keeps
what was read under `read_as`. Until the form is approved the file name ends in `.draft.values.json`.

## Accuracy

Measured on 16 pages from 10 IRS forms, turned into simulated scans:

| | Result |
|---|---|
| Blanks found | 682 of 700 (97%) |
| Labels judged correct | 574 of 681 (84%) |

Treat these as optimistic. The labeling rules were tuned on these same forms, real scans are messier,
and labels were scored by word overlap with each form's screen-reader text. See
[evals](./evals/README.md) for scores per form and how to repeat the measurement.

Reading typed values back was measured on one 12-page form, using copies this program filled in
itself. On 8 copies kept aside until the end, with text deliberately placed a little off:

| | Digital PDF | Scans at 150 to 200 dpi | Scans at 100 dpi |
|---|---|---|---|
| Text blanks exactly right | 752 of 752 | 2,181 of 2,256 (96.7%) | 701 of 752 (93.2%) |
| Wrong and not flagged | 0 | 0 | 2 |
| Values in the wrong blank | 0 | 0 | 0 |
| Checkboxes right | 888 of 888 | 2,664 of 2,664 | 888 of 888 |

Both unflagged errors were an ø read as an o. These copies are easier than real ones. The only real ones
tried so far were five short, digitally signed copies of other forms. Every value was right when read
digitally. As simulated scans, 90% to 99% of the text was exactly right and every error was flagged.
Paper copies with handwriting, stamps or initials have not been tried.

## Limits

- Tables get approximate labels, and phone photos or badly skewed scans are not supported yet.
- `extract` reads typed text only, not handwriting. Scan at 200 dpi or more: below about 140, a comma
  and a full stop look the same, so many values are flagged.
- English only. Signatures are left for you to sign by hand.
- **Only open PDFs you trust.** pypdf 7.4.2 has a known flaw, CVE-2026-156183, that lets a crafted
  PDF use up memory. Upgrade when a fix is released, and do not accept uploads from strangers
  until then.
- Schemas, answers and filled forms are saved unencrypted. Git ignores the usual file names, but
  check before you commit.

## Development

```bash
pytest
ruff check .
python evals/run.py      # accuracy, compared with the last accepted scores
python evals/clean.py    # remove generated files
```

## License

Source-available under the [PolyForm Noncommercial License 1.0.0](./LICENSE.md). Commercial use needs
separate permission. See [third-party notices](./docs/THIRD_PARTY_NOTICES.md).

Required Notice: Copyright 2026 Nolan Cunningham (https://github.com/GoTendryl/theformsmanager.git)
