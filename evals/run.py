"""Measure field finding and labeling on simulated scans of public fillable forms.

The PDFs' own fields are the answer key for positions. Their embedded screen-reader text, which
the pipeline never reads, is the answer key for labels. Usage: python evals/run.py [-v] fw9 fw7 ...
"""

import io
import json
import re
import sys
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


def main():
    verbose = "-v" in sys.argv
    totals = np.zeros(5, int)
    for name in [a for a in sys.argv[1:] if a != "-v"]:
        path = HERE / "data" / f"{name}.pdf"
        truth, _ = native_fields(path)
        speech = spoken(path)
        sizes = [g.size for g in geometries(path)]
        for page in sorted({f.page for f in truth}):
            fields, groups = label_page(*observe(path, page), sizes[page])
            want = [f for f in truth if f.page == page]
            left, found, graded, good = list(fields), 0, 0, 0
            for f in want:
                best = max(left, key=lambda d: iou(d.bbox, f.bbox), default=None)
                if not best or iou(best.bbox, f.bbox) < 0.3:
                    if verbose:
                        print("   MISSED", f.kind, [round(v, 2) for v in f.bbox])
                    continue
                left.remove(best)
                found += 1
                answer = f.label or speech.get(f.native_name)
                if answer:
                    graded += 1
                    ok = label_ok(best.label, answer)
                    good += ok
                    if verbose and not ok:
                        print(
                            f"   {best.kind} {best.label[:90]!r} ({best.label_confidence}) WANT {answer[-110:]!r}"
                        )
            print(
                f"{name} p{page + 1}: found {found}/{len(want)}, extra {len(left)}, labels {good}/{graded}, groups {len(groups)}",
                flush=True,
            )
            totals += [found, len(want), len(left), good, graded]
    print("TOTAL found {}/{} extra {} labels {}/{}".format(*totals))


if __name__ == "__main__":
    main()
