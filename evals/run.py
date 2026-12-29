"""Measure field finding and labeling on simulated scans of fillable forms.

The PDFs' own fields are the answer key for positions. Their embedded screen-reader text, which
the pipeline never reads, is the answer key for labels. See evals/README.md.
"""

import argparse
import io
import json
import os
import re
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image
from pypdf import PdfReader

from formsmanager.detect import detect, iou
from formsmanager.label import label_page
from formsmanager.pdf import Word, geometries, native_fields, render
from formsmanager.schema import FormField
from formsmanager.text import ocr_words

HERE = Path(__file__).parent
BASELINE = HERE / "baseline.json"
STOP = {
    "the",
    "a",
    "an",
    "of",
    "or",
    "and",
    "to",
    "if",
    "in",
    "for",
    "your",
    "you",
    "this",
    "is",
    "on",
    "see",
    "instructions",
}


def scan(image, seed=0):
    a = np.asarray(image.convert("L"), dtype=np.float32) * 0.94 + 8
    a += np.random.default_rng(seed).normal(0, 5, a.shape)
    image = Image.fromarray(a.clip(0, 255).astype("uint8"))
    image = image.rotate(0.4, Image.Resampling.BICUBIC, fillcolor=245)
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=70)
    return Image.open(buffer).convert("RGB")


def spoken(path):
    """Map 'Page1.f1_01[0]' style keys to screen-reader text from the XFA template."""
    import xml.etree.ElementTree as ET

    xfa = list(PdfReader(path).trailer["/Root"]["/AcroForm"].get("/XFA") or [])
    parts = dict(zip(map(str, xfa[0::2]), xfa[1::2]))
    if "template" not in parts:
        return {}
    out = {}

    def walk(node, name):
        counts = {}
        for child in node:
            tag = child.tag.split("}")[-1]
            if tag in ("subform", "field", "exclGroup", "area", "subformSet"):
                key = child.get("name")
                n = counts.get(key, 0)
                counts[key] = n + 1
                full = f"{name}.{key}[{n}]" if key else name
                if tag == "field":
                    speak = child.find("{*}assist/{*}speak")
                    if speak is not None and speak.text:
                        out[full.strip(".")] = " ".join(speak.text.split())
                walk(child, full)

    walk(ET.fromstring(parts["template"].get_object().get_data()), "")
    return out


def tokens(text):
    text = re.sub(r"\b(?:[A-Z] )+[A-Z]\b", lambda m: m[0].replace(" ", ""), text)  # "I R S"
    text = re.sub(r"[\u2018\u2019']", "", text.lower())
    return [t for t in re.findall(r"[a-z0-9]+", text) if t not in STOP]


def label_ok(label, truth):
    """Most words of our label occur in the answer, with or without its (parenthesised) hint."""
    bare = re.sub(r"\([^)]*\)", "", label)
    return _overlaps(label, truth) or _overlaps(bare, truth)


def _overlaps(label, truth):
    got = tokens(re.sub(r"\((part \d+ of|row) \d+\)$", "", label))
    if not any(len(t) > 1 and not t[0].isdigit() for t in got):
        return False
    known = set(tokens(truth))
    return sum(t in known for t in got) / len(got) >= 0.7


def observe(path, page):
    """Detector and OCR output, cached because labeling is what gets tuned."""
    cache = HERE / "out" / f"{path.stem}_p{page + 1}.json"
    if cache.exists():
        d = json.loads(cache.read_text("utf-8"))
        return [FormField(**f) for f in d["fields"]], [Word(t, tuple(b)) for t, b in d["words"]]
    image = scan(render(path, page, annotations=False))
    fields = [
        FormField(
            id=f"d{i}",
            page=page,
            bbox=d.bbox,
            kind=d.kind,
            confidence=d.confidence,
            source="detected",
        )
        for i, d in enumerate(detect(image))
    ]
    words = ocr_words(image)
    cache.parent.mkdir(exist_ok=True)
    cache.write_text(
        json.dumps(
            {"fields": [f.model_dump() for f in fields], "words": [[w.text, w.bbox] for w in words]}
        ),
        "utf-8",
    )
    return fields, words


def form_path(name):
    for folder in ("public", "private"):
        path = HERE / "forms" / folder / f"{name}.pdf"
        if path.exists():
            return path
    raise SystemExit(f"No form called {name}.pdf in evals/forms/public or evals/forms/private")


def observe_page(job):
    observe(form_path(job[0]), job[1])


def score_form(name):
    """Scores per page, plus a description of each mistake."""
    path = form_path(name)
    truth, _ = native_fields(path)
    speech = spoken(path) if truth else {}
    sizes = [g.size for g in geometries(path)]
    pages, mistakes = {}, {}
    for page in sorted({f.page for f in truth}):
        fields, _groups = label_page(*observe(path, page), sizes[page])
        want = [f for f in truth if f.page == page]
        left, notes = list(fields), []
        found = graded = good = 0
        for f in want:
            best = max(left, key=lambda d: iou(d.bbox, f.bbox), default=None)
            if not best or iou(best.bbox, f.bbox) < 0.3:
                notes.append(f"MISSED {f.kind} at {[round(v, 2) for v in f.bbox]}")
                continue
            left.remove(best)
            found += 1
            answer = f.label or speech.get(f.native_name)
            if answer:
                graded += 1
                if label_ok(best.label, answer):
                    good += 1
                else:
                    notes.append(f"{best.kind} {best.label[:90]!r} WANT {answer[-110:]!r}")
        key = f"{name} p{page + 1}"
        pages[key] = {
            "fields": len(want),
            "found": found,
            "extra": len(left),
            "labels_graded": graded,
            "labels_correct": good,
        }
        mistakes[key] = notes
    return pages, mistakes


def got_worse(now, before):
    return (
        now["found"] < before["found"]
        or now["labels_correct"] < before["labels_correct"]
        or now["extra"] > before["extra"]
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("forms", nargs="*", help="form names, such as fw9 (default: all public)")
    parser.add_argument("-v", "--verbose", action="store_true", help="list every mistake")
    parser.add_argument("--save-baseline", action="store_true", help="accept these scores")
    args = parser.parse_args()
    public = sorted(p.stem for p in (HERE / "forms" / "public").glob("*.pdf"))
    names = args.forms or public
    if args.save_baseline and names != public:
        parser.error("--save-baseline scores every public form, so do not name any")

    baseline = json.loads(BASELINE.read_text("utf-8")) if BASELINE.exists() else {}
    scores, worse = {}, []
    # Reading pages is the slow part, so share out pages and processor threads evenly.
    jobs = [(n, p) for n in names for p in sorted({f.page for f in native_fields(form_path(n))[0]})]
    workers = min(4, len(jobs)) or 1
    os.environ["FORMS_THREADS"] = str(max(1, (os.cpu_count() or 1) // 2 // workers))
    with ProcessPoolExecutor(max_workers=workers) as pool:
        list(pool.map(observe_page, jobs))
        for name, (pages, mistakes) in zip(names, pool.map(score_form, names)):
            if not pages:
                print(f"{name}: no built-in fields to score against; check its preview by eye")
            for key, s in pages.items():
                before = baseline.get(key)
                worse += [key] if before and got_worse(s, before) else []
                print(
                    f"{key}: found {s['found']}/{s['fields']}, extra {s['extra']}, "
                    f"labels {s['labels_correct']}/{s['labels_graded']}"
                    + ("  WORSE than baseline" if key in worse else ""),
                    flush=True,
                )
                for note in mistakes[key] if args.verbose else ():
                    print("   ", note)
            scores.update(pages)

    if scores:
        t = {k: sum(s[k] for s in scores.values()) for k in next(iter(scores.values()))}
        print(
            f"TOTAL found {t['found']}/{t['fields']}, extra {t['extra']}, "
            f"labels {t['labels_correct']}/{t['labels_graded']}"
        )
    if args.save_baseline:
        BASELINE.write_text(json.dumps(scores, indent=2) + "\n", "utf-8")
        print(f"Saved {BASELINE.name}")
    elif worse:
        raise SystemExit(f"Worse than baseline: {', '.join(worse)}")


if __name__ == "__main__":
    main()
