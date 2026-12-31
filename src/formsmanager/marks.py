"""Use what the page itself draws (rules, square boxes) to correct what the detector reported.

Digital forms draw their blanks as vector lines, which are exact. Scans have none of this, and then
only the check for blank paper applies.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from statistics import median

import numpy as np
import pypdfium2 as pdfium
from PIL import Image
from pypdfium2 import raw

from .detect import Detection
from .pdf import PageGeometry, Word, clip
from .schema import BBox

# All distances are in points on the displayed page, origin top left.
SNAP = 6.0
DATE_WIDTH = 58.0  # Room for 01/02/2026 at a readable size.
CAPTION = re.compile(r"\([^()]*(?:\([^()]*\)[^()]*)*\)")
DASHES = re.compile(r"-{3,}")


@dataclass
class Marks:
    rules: list[tuple[float, float, float]] = field(default_factory=list)  # x0, y, x1
    boxes: list[BBox] = field(default_factory=list)
    uprights: int = 0

    @property
    def tabular(self) -> bool:
        """Cells rather than lines to write on."""
        return self.uprights > 20


def _is_rectangle(obj) -> bool:
    n = raw.FPDFPath_CountSegments(obj.raw)
    kinds = [raw.FPDFPathSegment_GetType(raw.FPDFPath_GetPathSegment(obj.raw, i)) for i in range(n)]
    return 4 <= n <= 6 and raw.FPDF_SEGMENT_BEZIERTO not in kinds


def read_marks(
    path: str | Path, page: int, geometry: PageGeometry, detections: list[Detection]
) -> Marks:
    marks = Marks()
    width, height = geometry.size

    def points(rect) -> BBox:
        x0, y0, x1, y1 = geometry.from_user(rect)
        return x0 * width, y0 * height, x1 * width, y1 * height

    rules: list[list[float]] = []
    with pdfium.PdfDocument(path) as doc:
        pdf_page = doc[page]
        for obj in pdf_page.get_objects(max_depth=1):
            if obj.type != raw.FPDF_PAGEOBJ_PATH:
                continue
            x0, y0, x1, y1 = points(obj.get_bounds())
            w, h = x1 - x0, y1 - y0
            if h < 1.5 and w > 12:
                rules.append([x0, (y0 + y1) / 2, x1])
            elif w < 2.2 and h > 6:
                marks.uprights += 1
            elif 5 < w < 16 and 5 < h < 16 and abs(w - h) < 2.5 and _is_rectangle(obj):
                marks.boxes.append((x0, y0, x1, y1))

        text = pdf_page.get_textpage()
        glyphs: dict[tuple[int, int], list[BBox]] = {}
        for i in range(text.count_chars()):
            code = raw.FPDFText_GetUnicode(text, i)
            if code == ord("_"):
                x0, _, x1, y1 = points(text.get_charbox(i))
                if rules and abs(rules[-1][1] - y1) < 2 and -3 < x0 - rules[-1][2] < 3:
                    rules[-1][2] = x1
                else:
                    rules.append([x0, y1, x1])
            elif code < 32 or code > 0x2000:
                box = points(text.get_charbox(i))
                if box[2] - box[0] > 3 and box[3] - box[1] > 3:
                    glyphs.setdefault((code, round(box[2] - box[0])), []).append(box)

    # A symbol the detector repeatedly saw as a checkbox is a checkbox everywhere on the page.
    seen = [_points(d.bbox, geometry.size) for d in detections if d.kind == "checkbox"]
    for found in glyphs.values():
        hits = sum(any(_center_in(b, s) for s in seen) for b in found)
        if hits >= 3 and hits > 0.7 * len(found):
            marks.boxes += found

    rules.sort(key=lambda r: (round(r[1]), r[0]))
    for x0, y, x1 in rules:
        last = marks.rules[-1] if marks.rules else None
        if last and abs(last[1] - y) < 1 and x0 - last[2] < 1.5:
            marks.rules[-1] = (last[0], last[1], max(last[2], x1))
        else:
            marks.rules.append((x0, y, x1))
    marks.rules = [r for r in marks.rules if r[2] - r[0] > 12]
    return marks


def _points(box: BBox, size: tuple[float, float]) -> BBox:
    return box[0] * size[0], box[1] * size[1], box[2] * size[0], box[3] * size[1]


def _center_in(box: BBox, other: BBox, slack: float = 1.0) -> bool:
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return other[0] - slack < cx < other[2] + slack and other[1] - slack < cy < other[3] + slack


def _on_blank_paper(box: BBox, image: Image.Image) -> bool:
    """The detector sometimes imagines a blank to match the other column. Real ones have ink."""
    w, h = image.size
    pad = 3 / 792 * h
    area = image.convert("L").crop(
        (
            int(max(0, box[0] * w - pad)),
            int(max(0, box[1] * h - pad)),
            int(min(w, box[2] * w + pad)),
            int(min(h, box[3] * h + pad)),
        )
    )
    pixels = np.asarray(area, dtype=np.int16)
    if not pixels.size:
        return True
    return int(np.median(pixels)) - int(np.percentile(pixels, 0.2)) < 40


def _underlined(box: BBox, image: Image.Image) -> bool:
    w, h = image.size
    pad = 5 / 792 * h
    area = (int(box[0] * w), int(box[3] * h - pad), int(box[2] * w), int(box[3] * h + pad))
    pixels = np.asarray(image.convert("L").crop(area), dtype=np.int16)
    if pixels.size == 0:
        return False
    dark = (pixels < np.median(pixels) - 40).mean(axis=1) > 0.6
    return 0 < dark.sum() < 2.5 / 792 * h  # Thicker bars divide sections.


def _outlined(box: BBox, image: Image.Image) -> bool:
    """A checkbox shows a dark edge on its left and right."""
    w, h = image.size
    pad = 2 / 792 * h
    x0, y0, x1, y1 = box[0] * w - pad, box[1] * h - pad, box[2] * w + pad, box[3] * h + pad
    pixels = np.asarray(
        image.convert("L").crop((int(x0), int(y0), int(x1), int(y1))), dtype=np.int16
    )
    if pixels.size == 0:
        return False
    dark = (pixels < np.median(pixels) - 40).mean(axis=0)
    third = max(1, len(dark) // 3)
    return dark[:third].max() > 0.45 and dark[-third:].max() > 0.45


def captions_below(rule: tuple[float, float, float], words: list[tuple[str, BBox]]) -> list:
    """Parenthesised captions just under a rule, such as "(Seller)      (Date)"."""
    below = [
        (t, b)
        for t, b in words
        if rule[0] - 8 < b[0] < rule[2] and 2 < b[3] - rule[1] < 27 and b[1] > rule[1] - 3
    ]
    if not below:
        return []
    first = min(b[3] for _, b in below)
    line = sorted((i for i in below if i[1][3] - first < 3), key=lambda i: i[1][0])
    text, starts = "", []
    for t, b in line:
        starts.append((len(text), b))
        text += t + " "
    found = []
    for m in CAPTION.finditer(text):
        inside = [b for at, b in starts if m.start() <= at < m.end()]
        if inside and re.search(r"[A-Za-z]{3}", m[0]):
            found.append((m[0], inside[0][0], inside[-1][2]))
    # Prose that merely contains brackets is not a caption.
    if not CAPTION.sub("", text).strip(" -"):
        return found
    return _plain_captions(rule, line)


def _plain_captions(rule: tuple[float, float, float], line: list) -> list:
    """Captions without brackets: a few short phrases spread along the rule."""
    parts: list[list] = []
    for t, b in line:
        if parts and b[0] - parts[-1][-1][1][2] < 12:
            parts[-1].append((t, b))
        else:
            parts.append([(t, b)])
    if len(parts) < 2 or line[0][1][3] - rule[1] > 18:
        return []
    if any(len(p) > 3 or not p[0][0][:1].isupper() for p in parts):
        return []
    if not any(p[0][0].lower() in ("date", "city", "zip") for p in parts):
        return []
    return [(f"({' '.join(t for t, _ in p)})", p[0][1][0], p[-1][1][2]) for p in parts]


def reconcile(
    detections: list[Detection],
    marks: Marks,
    words: list[Word],
    image: Image.Image,
    size: tuple[float, float],
) -> list[Detection]:
    """Drop imagined blanks, line the rest up with the drawn marks, and add any that were missed."""
    text = [(w.text, _points(w.bbox, size)) for w in words]
    dashes = [b for t, b in text if DASHES.search(t)]
    kept: list[Detection] = []
    for d in detections:
        box = _points(d.bbox, size)
        if _on_blank_paper(d.bbox, image):
            continue
        if (
            d.kind != "checkbox"
            and box[3] - box[1] < 11
            and any(_center_in(box, b) for b in dashes)
        ):
            continue
        kept.append(d)

    def fraction(x0, y0, x1, y1) -> BBox | None:
        return clip((x0 / size[0], y0 / size[1], x1 / size[0], y1 / size[1]))

    out: list[Detection] = []
    letters = [b for t, b in text if any(c.isalnum() for c in t)]
    unused = list(marks.boxes)
    ticks = [_points(d.bbox, size) for d in kept if d.kind == "checkbox"]
    matched = sum(any(_center_in(b, t) for b in marks.boxes) for t in ticks)
    uniform = len(marks.boxes) >= 10 and matched >= 0.9 * len(ticks)
    for d in kept:
        if d.kind != "checkbox":
            continue
        box = _points(d.bbox, size)
        drawn = next((b for b in unused if _center_in(b, box)), None)
        if drawn is None and marks.rules and any(_center_in(b, box, 0) for b in letters):
            continue  # Letters, not a box.
        if drawn is None and uniform:
            continue  # Every other box on the page is drawn the same way; this one is not.
        if drawn is None and marks.rules and not _outlined(d.bbox, image):
            continue
        if drawn:
            unused.remove(drawn)
            out.append(Detection("checkbox", fraction(*drawn) or d.bbox, d.confidence))
        else:
            out.append(d)
    for box in unused:
        inner = fraction(*box)
        if inner and not any(_center_in(b, box, 0) for b in letters):
            out.append(Detection("checkbox", inner, 0.9))

    texts = [d for d in kept if d.kind != "checkbox"]
    if marks.tabular:
        return out + texts
    heights = [
        (b := _points(d.bbox, size))[3] - b[1] for d in texts if _points(d.bbox, size)[3] > 0
    ]
    usual = min(18.0, median(heights)) if heights else 14.0
    claimed: set[int] = set()
    for rule in marks.rules:
        x0, y, x1 = rule
        # Text sitting on the rule means it is an underline.
        covered = sum(
            max(0.0, min(x1, b[2]) - max(x0, b[0]))
            for t, b in text
            if set(t) != {"_"} and -2 < b[3] - y < 5 and b[1] < y - 3
        )
        if covered > 0.35 * (x1 - x0):
            continue
        mine = [
            i
            for i, d in enumerate(texts)
            if i not in claimed
            and abs((b := _points(d.bbox, size))[3] - y) < SNAP
            and min(x1, b[2]) - max(x0, b[0]) > 0.5 * (b[2] - b[0])
        ]
        captions = captions_below(rule, text)
        if not mine:
            # Missed by the detector. Believe the rule only if words lead up to it, since borders
            # and footnote separators are drawn the same way.
            leads = [t for t, b in text if -40 < b[2] - x0 < 2 and abs(b[3] - y) < SNAP]
            if x1 - x0 < 20 or not any(c.isalpha() for t in leads for c in t):
                continue
        claimed.update(mine)
        found = sorted((texts[i] for i in mine), key=lambda d: d.bbox[0])
        top = min([_points(d.bbox, size)[1] for d in found], default=y - usual)
        top = max(top, y - 24)
        score = min((d.confidence for d in found), default=0.9)
        kind = found[0].kind if len(found) == 1 else "text"
        if len(captions) > 1:
            edges = [x0] + [c[1] - 2 for c in captions[1:]] + [x1]
            if "date" in captions[-1][0].lower():
                edges[-2] = max(edges[-3] + 30, min(edges[-2], x1 - DATE_WIDTH))
        else:
            edges = [x0, x1]
        for a, b in pairwise(edges):
            gap = 3 if b != x1 else 0
            if box := fraction(a, top, b - gap, y):
                out.append(Detection(kind, box, score))
    loose = [d for i, d in enumerate(texts) if i not in claimed]
    # With its lines known, a page has no other place to write except inside a drawn frame.
    return out + [d for d in loose if not marks.rules or _underlined(d.bbox, image)]


def garbled(words: list[Word]) -> bool:
    """The text layer decodes to nonsense, as it does when fonts carry a private encoding."""
    counts = Counter(
        bool(re.fullmatch(r"[\W_]*[^\W_]+(?:['\u2019.,&/\-][^\W_]+)*[\W_]*", w.text))
        for w in words
        if len(w.text) > 2 and set(w.text) - set("_.-")
    )
    return counts[False] > counts[True]
