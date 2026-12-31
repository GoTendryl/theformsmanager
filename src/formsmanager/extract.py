"""Read the values back out of a completed copy of a form that has already been mapped.

Everything is judged against the blank: what is on the completed page but not on the blank was
written by someone. Whatever cannot be read with certainty is reported, never guessed.
"""

from __future__ import annotations

import itertools
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from .align import (
    BlankPage,
    Code,
    GivenPage,
    Placement,
    find_code,
    ink,
    load_blank,
    missing_print,
    print_left,
    recognise,
)
from .detect import threads
from .fill import WrongForm
from .normalise import KINDS, date, normalise
from .pdf import (
    Word,
    digital_characters,
    digital_words,
    file_sha256,
    geometries,
    join_characters,
    scan_resolution,
)
from .schema import BBox, Form, FormField
from .text import ocr_words

# Sizes are in pixels of the blank page at 200 dpi, so 100 pixels is 36 points.
POINT = 200 / 72
SPECK = 8  # Pieces of ink smaller than this are dust, unless they sit among larger ones.
EMPTY_INK = 14  # A blank with less added ink than this is empty.
TEXT_INK = 40  # One with more has something written in it. Between the two it is unclear.
BOX_EMPTY, BOX_MARKED = 0.015, 0.06  # Share of a checkbox's inside that is covered.
SIGNATURE_EMPTY, SIGNATURE_PRESENT = 40, 150
SLIGHT = 12 * POINT  # How far text may run past its blank before that is worth a warning.
SURE = 0.6  # Least certain character in a reading. Lower than this is flagged.
HOPELESS = 0.3
COARSE = 140  # In a scan with fewer dots per inch, a comma and a full stop look the same.

# A one for an l, or a zero for an O, next to letters or digits it does not belong with.
# No English word starts with an l and another consonant, so "lvy" was probably "Ivy".
LOOKALIKE = re.compile(
    r"[a-z][10|]|[|]|\b[10][a-z]{2,}|\d[lIO]|\b[lIO]\d|[a-z][A-Z]\b|\bl[b-df-hj-km-tv-xz]"
)
ORDINAL = re.compile(r"\b\d*(?:1st|0th|1th)\b")
# A space that may have been lost: "12Main", "lot4", "May 1,2027".
RUN_ON = re.compile(
    r"\d(?!(?:st|nd|rd|th)\b)[A-Za-z][a-z]|[a-z]{2}\d|\)[\w(]|[\w,]\(|,(?!\d{3}(?!\d))\w|\.[^\W\d_]{2}"
)
# Added to the top of every page by signing services. Not part of what anyone wrote.
STAMP = re.compile(
    r"(?:authentisign|docusign|dotloop|dropbox sign|adobe)\b.*\b(?:id|signature)\b", re.IGNORECASE
)
# A full stop where a sentence goes on is probably a comma.
MID_SENTENCE = re.compile(r"[\w)]\. (?:[a-z(])|[\d)]\. ")


@lru_cache(maxsize=1)
def _reader():
    # A second engine, because switching steps off on the shared one would switch them off for good.
    from rapidocr import RapidOCR

    return RapidOCR(
        params={
            "Global.log_level": "error",
            "Global.use_det": False,
            "Global.use_cls": False,
            "Global.return_word_box": True,
            "EngineConfig.onnxruntime.intra_op_num_threads": threads() or -1,
        }
    )


FULL_WIDTH = str.maketrans("，。：；（）！？＃＄％＆－／’‘“”", ",.:;()!?#$%&-/''\"\"")


def read_line(image: np.ndarray) -> tuple[str, float]:
    """One line of print, and how sure the least certain character is."""
    result = _reader()(cv2.cvtColor(image, cv2.COLOR_GRAY2BGR))
    if not result.txts or not result.txts[0].strip():
        return "", 0.0
    info = result.word_results[0] if result.word_results else None
    sure = min(info.confs) if info is not None and info.confs else result.scores[0]
    return " ".join(result.txts[0].translate(FULL_WIDTH).split()), float(sure)


def _plain(text: str) -> str:
    """Without the spaces next to punctuation. Those between words and numbers matter."""
    return re.sub(r"(?<!\w) +| +(?!\w)", "", text)


class Page:
    """A completed page laid over its blank, with everything that was added to it."""

    def __init__(self, path, placement: Placement, form: Form):
        self.placement = placement
        self.blank = blank = placement.blank
        self.number = placement.given.number
        self.width, self.height = blank.size
        self.fields = [f for f in form.fields if f.page == blank.number]
        self.dark = ink(placement.warp())
        self.print, self.gone = print_left(blank, self.dark)
        # Print may land a pixel or so away from where the blank has it. Pale print counts here.
        pale = ((blank.gray < 225) & ~self.gone).astype(np.uint8)
        self.near = cv2.dilate(pale, np.ones((5, 5), np.uint8)) > 0
        self.added = self.dark & ~self.near
        self.resolution = scan_resolution(path, self.number)
        self.coarse = self.resolution is not None and self.resolution < COARSE
        self.words = self._typed(path)
        self.method = "ocr" if self.words is None else "digital"
        self._share_out()
        self._dates_beside_signatures()

    def pixels(self, bbox: BBox) -> tuple[int, int, int, int]:
        x0, y0, x1, y1 = bbox
        w, h = self.width, self.height
        return round(x0 * w), round(y0 * h), round(x1 * w), round(y1 * h)

    def _typed(self, path) -> list[Word] | None:
        """Words in the text layer that the blank does not have, or None if it has no use."""
        given = self.placement.given
        if self.resolution is not None:
            return None
        size = self.blank.geometry.size
        there: dict[str, list[tuple[float, float]]] = {}
        for item in digital_characters(self.blank.path, self.blank.number, self.blank.geometry):
            if item:
                x0, y0, x1, y1 = item[1]
                there.setdefault(item[0], []).append(((x0 + x1) / 2, (y0 + y1) / 2))
        total, found, new = sum(map(len, there.values())), 0, []
        for item in digital_characters(path, self.number, given.geometry):
            if item is None:
                new.append(None)
                continue
            box = self.placement.to_blank(item[1])
            x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
            spots = there.get(item[0], [])
            near = [
                s for s in spots if abs(s[0] - x) * size[0] < 1.5 and abs(s[1] - y) * size[1] < 1.5
            ]
            if near:
                spots.remove(near[0])
                found += 1
                new.append(None)
            else:
                new.append((item[0], box))
        if not total or found < 0.9 * total:
            return None
        return join_characters(new, size)

    def _reach(self) -> list[tuple[int, int, int, int]]:
        """The area of each blank. Without ruled lines there is no gap between those of a block."""
        boxes = [self.pixels(f.bbox) for f in self.fields]
        last: dict[str, int] = {}
        for n, f in enumerate(self.fields):
            before = last.get(f.continues) if f.continues else None
            if before is not None and self.unruled(f) and boxes[before][3] < boxes[n][3]:
                x0, y0, x1, y1 = boxes[n]
                boxes[n] = (x0, min(y0, boxes[before][3]), x1, y1)
            last[f.continues or f.id] = n
        return boxes

    def _share_out(self) -> None:
        """Decide which blank each piece of added ink and each added word belongs to."""
        count, self.pieces, stats, centres = cv2.connectedComponentsWithStats(
            self.added.astype(np.uint8), connectivity=8
        )
        self.stats, self.centres = stats, centres
        owner = np.full(count, -1)
        boxes = self.boxes = self._reach()
        self.inside: dict[str, float] = {}

        # Bridge the small gaps left where a mark crosses the form's own lines.
        joined = cv2.dilate(self.added.astype(np.uint8), np.ones((7, 7), np.uint8))
        _, self.clusters = cv2.connectedComponents(joined, connectivity=8)
        cluster = np.zeros(count, dtype=int)
        cluster[self.pieces[self.added]] = self.clusters[self.added]

        big = [i for i in range(1, count) if stats[i, 4] >= 3]
        ticked = set()
        for f, (x0, y0, x1, y1) in zip(self.fields, boxes):
            if f.kind == "checkbox":
                patch = self.added[y0 + 3 : y1 - 3, x0 + 3 : x1 - 3]
                self.inside[f.id] = float(patch.mean()) if patch.size else 0.0
                if self.inside[f.id] >= BOX_EMPTY:
                    ticked |= set(np.unique(self.clusters[y0:y1, x0:x1])) - {0}
        texts = [n for n, f in enumerate(self.fields) if f.kind == "text"]
        for i in big:
            x, y = centres[i]
            best, distance = -1, 1e9
            for n in texts:
                x0, y0, x1, y1 = boxes[n]
                if not x0 - 4 <= x <= x1 + 4:
                    continue
                if x < x0 + 6 and cluster[i] in ticked:
                    continue  # The tail of a tick in the checkbox before this blank.
                # Tails hang below a line; tall letters may rise above the blank.
                off = max(0.0, y0 - y) if y < y1 else (y - y1) * 0.8
                if off <= 4 * POINT and off < distance:
                    best, distance = n, off
            if best >= 0 and stats[i, 3] <= 1.8 * (boxes[best][3] - boxes[best][1]):
                owner[i] = best
        for n, f in enumerate(self.fields):
            x0, y0, x1, y1 = boxes[n]
            if f.kind == "text" or self.inside.get(f.id, 1) < BOX_EMPTY:
                continue
            touched = set(np.unique(self.clusters[y0:y1, x0:x1])) - {0}
            for i in big:
                if cluster[i] in touched and owner[i] < 0:
                    owner[i] = n
        self.owner = owner
        self._extend(big, cluster)
        # What nobody owns, gathered into marks.
        loose: dict[int, list[int]] = {}
        for i in big:
            if owner[i] < 0:
                loose.setdefault(cluster[i], []).append(i)
        self.loose = [ids for ids in loose.values() if sum(stats[i, 4] for i in ids) >= 60]

        self.typed: dict[str, list[Word]] = {f.id: [] for f in self.fields}
        self.stray: list[Word] = []
        self.crowded: set[str] = set()
        previous: tuple[int, Word] | None = None
        for w in self.words or []:
            n = self._home(w)
            if previous and self._follows(previous[1], w):
                if n is None:
                    n = previous[0]  # The text ran on past the end of its blank.
                elif n != previous[0] and self.fields[previous[0]].kind == "text":
                    self.crowded |= {self.fields[n].id, self.fields[previous[0]].id}
            if n is None:
                self.stray.append(w)
                previous = None
            else:
                self.typed[self.fields[n].id].append(w)
                previous = (n, w)

    def _home(self, word: Word) -> int | None:
        x0, y0, x1, y1 = self.pixels(word.bbox)
        x, y = (x0 + x1) / 2, (y0 + y1) / 2
        best, distance = None, 4 * POINT
        for n, (a, b, c, d) in enumerate(self.boxes):
            # The start of a word decides, as it may run on past the end of the blank.
            if a - 4 <= min(x, x0 + (y1 - y0)) <= c + 4:
                off = max(0.0, b - y, y - d)
                if off < distance:
                    best, distance = n, off
        return best

    def _follows(self, before: Word, word: Word) -> bool:
        a, b = self.pixels(before.bbox), self.pixels(word.bbox)
        height = max(1, a[3] - a[1])
        return abs(a[3] - b[3]) < 0.3 * height and -2 <= b[0] - a[2] < 0.7 * height

    def _extend(self, big: list[int], cluster: np.ndarray) -> None:
        """Follow writing that runs on past the end of its blank."""
        self.overrun: dict[str, float] = {}
        free = [i for i in big if self.owner[i] < 0]
        for n, f in enumerate(self.fields):
            if f.kind != "text":
                continue
            _x0, y0, x1, y1 = self.boxes[n]
            mine = [i for i in big if self.owner[i] == n]
            if not mine:
                continue
            end = max(self.stats[i, 0] + self.stats[i, 2] for i in mine)
            for i in sorted(free, key=lambda i: self.stats[i, 0]):
                left, _top, width, height, _ = self.stats[i]
                if self.owner[i] >= 0 or left < x1 - 6 or left - end > 5 * POINT:
                    continue
                if y0 - 8 <= self.centres[i][1] <= y1 + 6 and height <= 1.8 * (y1 - y0):
                    self.owner[i] = n
                    end = max(end, left + width)
            if end > x1 + 4:
                self.overrun[f.id] = end - x1

    def pieces_of(self, field: FormField) -> list[int]:
        n = self.fields.index(field)
        mine = [int(i) for i in np.nonzero(self.owner == n)[0]]
        solid = [i for i in mine if self.stats[i, 4] >= SPECK]
        if not solid:
            return []
        # Keep small pieces, such as full stops, only where they are among larger ones.
        x0, y0, x1, y1 = self._around(solid)
        reach = y1 - y0
        return [
            i
            for i in mine
            if x0 - reach <= self.centres[i][0] <= x1 + reach
            and y0 - 4 <= self.centres[i][1] <= y1 + 6
        ]

    def unruled(self, field: FormField) -> bool:
        """Whether the line to write on is gone, so that text need not keep to it."""
        x0, y0, x1, y1 = self.pixels(field.bbox)
        return bool(self.gone[y0 : y1 + 6, x0:x1].any(axis=0).mean() > 0.5)

    def _dates_beside_signatures(self) -> None:
        """Move a date to its blank. Signing services often put it over the end of the signature."""
        for n, f in enumerate(self.fields):
            if f.kind != "signature":
                continue
            _, top, right, bottom = self.boxes[n]
            for m, g in enumerate(self.fields):
                left, above, _, below = self.boxes[m]
                level = min(bottom, below) - max(top, above) > 0.5 * (bottom - top)
                if g.value_type == "date" and level and -6 <= left - right <= 40 * POINT:
                    self._move_date(n, m)
                    break

    def _move_date(self, signature: int, blank: int) -> None:
        ours, theirs = self.fields[blank].id, self.fields[signature].id
        words = sorted(self.typed[theirs] + self.typed[ours], key=lambda w: w.bbox[0])
        for start in range(max(0, len(words) - 4), len(words)):
            if date(" ".join(w.text for w in words[start:])):
                self.typed[ours] = words[start:]
                self.typed[theirs] = words[:start]
                break
        pieces = [int(i) for i in np.nonzero(np.isin(self.owner, (signature, blank)))[0]]
        pieces.sort(key=lambda i: self.stats[i, 0])
        clumps: list[list[int]] = []
        end = -1e9
        for i in pieces:
            left, _, width, _, _ = self.stats[i]
            if left - end > 5 * POINT:
                clumps.append([])
            clumps[-1].append(i)
            end = max(end, left + width)
        if not clumps or all(self.owner[i] == blank for i in clumps[-1]):
            return
        if self.typed[ours] or date(self.ocr(clumps[-1])[0]):
            self.owner[clumps[-1]] = blank

    def _around(self, pieces: list[int]) -> tuple[int, int, int, int]:
        s = self.stats[pieces]
        return (
            int(s[:, 0].min()),
            int(s[:, 1].min()),
            int((s[:, 0] + s[:, 2]).max()),
            int((s[:, 1] + s[:, 3]).max()),
        )

    def _rows(self, pieces: list[int], block: bool = False) -> list[tuple[int, int, int, int]]:
        """One box per line of writing. Small print may be set in two lines on one blank."""
        x0, y0, x1, y1 = self._around(pieces)
        rows = np.isin(self.pieces[y0:y1, x0:x1], pieces).sum(axis=1)
        # In a block, a few tails may reach down into the next line.
        rows = rows > (0.04 * np.percentile(rows, 95) if block else 0)
        bands, start = [], None
        for y, on in enumerate([*rows.tolist(), False]):
            if on and start is None:
                start = y
            elif not on and start is not None:
                bands.append((start, y))
                start = None
        if len(bands) < 2 or sum(b - a >= 10 for a, b in bands) < 2:
            return [(x0, y0, x1, y1)]
        merged: list[list[int]] = []
        for a, b in bands:
            if merged and (b - a < 10 or merged[-1][1] - merged[-1][0] < 10):
                merged[-1][1] = b
            else:
                merged.append([a, b])
        found = []
        for a, b in merged:
            # Only as wide as its own writing, or the form's print beside a short row is read too.
            here = [i for i in pieces if y0 + a <= self.centres[i][1] <= y0 + b]
            left, _, right, _ = self._around(here) if here else (x0, 0, x1, 0)
            found.append((left, y0 + a, right, y0 + b))
        return found

    def ocr(
        self, pieces: list[int], block: bool = False
    ) -> tuple[str, float, list[str], list[str]]:
        """Text, certainty, problems, and other readings of some added ink."""
        texts, certainty, problems, others = [], 1.0, [], []
        for box in [part for row in self._rows(pieces, block) for part in self._split(row, pieces)]:
            text, sure, issue, also = self._ocr_row(box)
            texts.append(text)
            certainty = min(certainty, sure)
            problems += issue
            others += also
        return " ".join(t for t in texts if t), certainty, sorted(set(problems)), others

    def _split(self, row, pieces: list[int]) -> list[tuple[int, int, int, int]]:
        """Cut a row at wide gaps, as in "1540      Main Street", which confuse the reader."""
        x0, y0, x1, y1 = row
        wide = max(12 * POINT, 1.3 * (y1 - y0))
        parts: list[list[int]] = []
        here = [i for i in pieces if y0 <= self.centres[i][1] <= y1]
        for i in sorted(here, key=lambda i: self.stats[i, 0]):
            left, _, width, height, _ = self.stats[i]
            # A full stop or a hyphen is not worth reading alone.
            if not parts or (left - parts[-1][1] > wide and height >= 12):
                parts.append([left, left + width])
            else:
                parts[-1][1] = max(parts[-1][1], left + width)
        if len(parts) < 2:
            return [row]
        parts[0][0], parts[-1][1] = min(x0, parts[0][0]), max(x1, parts[-1][1])
        return [(int(a), y0, int(b), y1) for a, b in parts]

    def _crop(self, box, pad: tuple[int, int], zoom: float, erase: bool) -> np.ndarray:
        x0, y0, x1, y1 = box
        x0, x1 = max(0, x0 - pad[0]), min(self.width, x1 + pad[0])
        y0, y1 = max(0, y0 - pad[1]), min(self.height, y1 + pad[1])
        w, h = self.width, self.height
        crop = self.placement.warp((x0 / w, y0 / h, x1 / w, y1 / h), zoom)
        printed = self.print[y0:y1, x0:x1].astype(np.uint8)
        line = cv2.morphologyEx(printed, cv2.MORPH_OPEN, np.ones((1, 45), np.uint8))
        line = cv2.dilate(line, np.ones((3, 1), np.uint8))
        words = cv2.dilate(printed & ~line, np.ones((3, 3), np.uint8)) & ~line
        size = crop.shape[::-1]
        crop[cv2.resize(words, size, interpolation=cv2.INTER_NEAREST) > 0] = 240
        if erase:  # Otherwise keep the line under the text, but never the words beside it.
            _bridge(crop, cv2.resize(line, size, interpolation=cv2.INTER_NEAREST) > 0)
        return crop

    def _dot_on_line(self, box) -> bool:
        """A full stop or comma whose lower end is lost in the line it sits on."""
        x0, y0, x1, y1 = box
        middle = (y0 + y1) / 2
        for i in range(1, len(self.stats)):
            left, top, width, height, area = self.stats[i]
            if not (x0 <= left < x1 and middle < top + height and top <= y1 + 4):
                continue
            if width <= 10 and height <= 12 and area >= 3:
                foot = self.near[top + height : top + height + 2, left : left + width]
                if foot.any():
                    return True
        return False

    def _ocr_row(self, box) -> tuple[str, float, list[str], list[str]]:
        tight = self._crop(box, (5, 4), 1.5, erase=True)
        loose = self._crop(box, (12, 9), 1.5, erase=False)
        wide = cv2.resize(tight, None, fx=1.4, fy=1, interpolation=cv2.INTER_CUBIC)
        readings = [read_line(i) for i in (tight, loose, wide)]
        votes = Counter(_plain(t) for t, _ in readings)
        winner, count = votes.most_common(1)[0]
        if count == 1:
            winner = _plain(max(readings, key=lambda r: r[1])[0])
        chosen = [r for r in readings if _plain(r[0]) == winner]
        text = Counter(t for t, _ in chosen).most_common(1)[0][0]
        sure = max(s for t, s in chosen)
        problems, others = [], []
        if count < 3:
            problems.append("readings_differ")
            others = sorted({t for t, _ in readings if _plain(t) != winner and t})
            sure = min(sure, 0.5)
        if MID_SENTENCE.search(text) or ("." in text and (self.coarse or self._dot_on_line(box))):
            problems.append("dot_or_comma_unsure")
        return text, sure, problems, others


def _bridge(crop: np.ndarray, line: np.ndarray) -> None:
    """Take out a printed line, carrying the strokes above it through to the strokes below."""
    rows = np.nonzero(line.any(axis=1))[0]
    if not len(rows):
        return
    for band in np.split(rows, np.nonzero(np.diff(rows) > 1)[0] + 1):
        top, end = band[0], band[-1] + 1
        above = crop[max(0, top - 1)].astype(float) if top else np.full(crop.shape[1], 240.0)
        below = crop[end].astype(float) if end < len(crop) else np.full(crop.shape[1], 240.0)
        for n, y in enumerate(range(top, end), 1):
            share = n / (end - top + 1)
            blend = above * (1 - share) + below * share
            crop[y] = np.where(line[y], blend, crop[y]).astype(np.uint8)


def _struck(page: Page, box) -> bool:
    """A long level stroke through the writing."""
    x0, y0, x1, y1 = box
    third = (y1 - y0) // 4
    band = page.added[y0 + third : y1 - third, x0:x1].astype(np.uint8)
    if band.shape[0] < 3 or band.shape[1] < 40:
        return False
    length = min(90, int(0.9 * band.shape[1]))
    return bool(cv2.erode(band, np.ones((1, length), np.uint8)).any())


def read_text(page: Page, field: FormField, *more: FormField) -> dict:
    """What is written on one line, or on several that have lost their ruled lines."""
    pieces, words = page.pieces_of(field), page.typed[field.id]
    if more:
        pieces = [i for f in (field, *more) for i in page.pieces_of(f)]
        mine = {id(w) for f in (field, *more) for w in page.typed[f.id]}
        words = [w for w in page.words or [] if id(w) in mine]
    area = int(page.stats[pieces, 4].sum()) if pieces else 0
    out = {"raw": None, "status": "empty", "method": page.method, "confidence": 1.0}
    problems: list[str] = []
    if words:
        out |= {"raw": " ".join(w.text for w in words), "status": "read"}
        boxes = [page.pixels(w.bbox) for w in words]
        beyond = max(b[2] for b in boxes) - page.pixels(field.bbox)[2]
        extra = [
            i
            for i in pieces
            if not any(
                b[0] - 6 <= page.centres[i][0] <= b[2] + 6
                and b[1] - 6 <= page.centres[i][1] <= b[3] + 6
                for b in boxes
            )
        ]
        if area < EMPTY_INK:
            problems.append("text_not_visible")
        if extra and page.stats[extra, 4].sum() > TEXT_INK:
            problems.append("other_marks")
        if field.id in page.crowded:
            problems.append("runs_into_another_blank")
        box = (
            min(b[0] for b in boxes),
            min(b[1] for b in boxes),
            max(b[2] for b in boxes),
            max(b[3] for b in boxes),
        )
        if _struck(page, box):
            problems.append("struck_through")
    elif area >= EMPTY_INK:
        out["method"] = "ocr"
        beyond = page.overrun.get(field.id, 0)
        text, sure, problems, others = page.ocr(pieces, block=bool(more))
        if area < TEXT_INK:
            problems.append("faint_marks")
        if _struck(page, page._around(pieces)):
            problems.append("struck_through")
        if sure < SURE and "readings_differ" not in problems:
            problems.append("low_confidence")
        if LOOKALIKE.search(ORDINAL.sub("", text)):
            problems.append("lookalike_characters")
        if RUN_ON.search(text) and "@" not in text:
            problems.append("spacing_unsure")
        if not text or sure < HOPELESS or area < TEXT_INK:
            out |= {"status": "unreadable", "confidence": round(sure, 3)}
            problems = [*problems, "unreadable"] if not problems else problems
            others = sorted({*others, text} - {""})
        else:
            out |= {"raw": text, "status": "read", "confidence": round(sure, 3)}
        if others:
            out["other_readings"] = others
    else:
        return out | {"problems": problems}
    if beyond > SLIGHT:
        problems.append("runs_past_blank")
    return out | {"problems": problems}


def _printed_beside(blank: BlankPage, field: FormField, right: bool) -> list[str]:
    """Words printed on the blank's own line, straight after it or straight before it."""
    x0, y0, x1, y1 = field.bbox
    level = [w for w in blank.words if y0 < (w.bbox[1] + w.bbox[3]) / 2 < y1 + 0.004]
    if right:
        return [w.text for w in level if w.bbox[0] >= x1 - 0.01]
    return [w.text for w in level if w.bbox[2] <= x0 + 0.01]


def separate_blanks(blanks: list[BlankPage], form: Form) -> set[str]:
    """Lines linked to an earlier one although the form prints more words after that one.

    A blank that carries on is followed by nothing. "____ paid by Owner" and "____ paid by Guest"
    are two blanks, and joining them would mix two answers.
    """
    fields = {f.id: f for f in form.fields}
    out, before = set(), {}
    for f in form.fields:
        if f.continues:
            above = before.get(f.continues, fields[f.continues])
            after = _printed_beside(blanks[above.page], above, right=True)
            if any(re.search(r"[\w)]", w) for w in after):
                out.add(f.id)
            before[f.continues] = f
    return out


def value_kind(blank: BlankPage, field: FormField) -> str:
    """The map's type, made exact by the signs printed beside the blank."""
    before = _printed_beside(blank, field, right=False)[-1:]
    after = _printed_beside(blank, field, right=True)[:1]
    if field.value_type in ("number", "text") and after and after[0].startswith("Dollar"):
        return "money"
    if field.value_type == "number":
        if before and before[0].endswith("$"):
            return "money"
        if after and (after[0].startswith("%") or after[0].casefold().startswith("percent")):
            return "percent"
        if re.search(r"\b(?:amount|fee)\b", field.label, re.IGNORECASE):
            return "money"  # Not every form prints a dollar sign.
    return field.value_type if field.value_type in KINDS else "text"


def _place(page: Page | None, field: FormField) -> dict:
    """Where to look on the completed copy: page from 1, and fractions of that page."""
    if page is None:
        return {"page": None, "form_page": field.page + 1, "bbox": None}
    w, h = page.width, page.height
    x0, y0, x1, y1 = field.bbox
    corners = np.array([[x, y, 1] for x in (x0 * w, x1 * w) for y in (y0 * h, y1 * h)])
    gh, gw = page.placement.given.gray.shape
    spots = corners @ page.placement.matrix.T / (gw, gh)
    box = [*spots.min(axis=0), *spots.max(axis=0)]
    return {
        "page": page.number + 1,
        "form_page": field.page + 1,
        "bbox": [round(float(min(1, max(0, v))), 5) for v in box],
    }


def _text_value(pages, form, blanks, field, lines, split) -> dict:
    read = []
    page = pages.get(field.page)
    together = len(lines) > 1 and page and all(f.page == field.page for f in lines)
    # Without its ruled lines a block is filled like a paragraph, so it is read as one.
    if together and sum(page.unruled(f) for f in lines) >= len(lines) / 2:
        block = read_text(page, *lines)
        x0, y0, x1, y1 = zip(*(f.bbox for f in lines))
        field = field.model_copy(update={"bbox": (min(x0), min(y0), max(x1), max(y1))})
        read = [block | {"id": field.id, "key": field.key} | _place(page, field)]
        lines = []
    for line in lines:
        page = pages.get(line.page)
        got = read_text(page, line) if page else {"raw": None, "status": "page_missing"}
        got = {"confidence": 0.0, "method": None, "problems": []} | got
        read.append(got | {"id": line.id, "key": line.key} | _place(page, line))
    filled = [r for r in read if r["status"] != "empty"]
    raw = " ".join(r["raw"] for r in filled if r["raw"]) or None
    problems = list(dict.fromkeys(p for r in read for p in r["problems"]))
    statuses = {r["status"] for r in read}
    status = next((s for s in ("page_missing", "unreadable", "read") if s in statuses), "empty")
    if len(read) > 1 and any(
        a["status"] == "empty" and b["status"] != "empty" for a, b in itertools.pairwise(read)
    ):
        problems.append("line_left_empty")
    expected = kind = value_kind(blanks[field.page], field)
    value = None
    if status == "read":
        kind, value = normalise(raw, expected)
        if value is None:
            problems.append(f"not_a_{kind}")
    if split:
        problems.append("map_joins_separate_blanks")
    out = {
        "id": field.id,
        "key": field.key,
        "label": field.label,
        "kind": "text",
        "status": status,
        "raw": raw,
        "value": value,
        "value_type": kind,
        "expected_type": expected,
        **_place(pages.get(field.page), field),
        "method": next((r["method"] for r in filled), read[0]["method"]),
        "confidence": min(r["confidence"] for r in read),
        "problems": problems,
    }
    others = {r["key"]: r["other_readings"] for r in read if "other_readings" in r}
    if others:
        out["other_readings"] = others if len(read) > 1 else next(iter(others.values()))
    if len(read) > 1:
        keep = ("id", "key", "raw", "status", "page", "bbox", "confidence")
        out["lines"] = [{k: r[k] for k in keep} for r in read]
    return out


def _tick(page: Page | None, field: FormField) -> dict:
    if page is None:
        return {"marked": None, "ink": None, "confidence": 0.0}
    share = page.inside[field.id]
    marked = share >= BOX_MARKED if share >= BOX_MARKED or share < BOX_EMPTY else None
    if marked is None:
        sure = 0.5
    elif marked:
        sure = min(1.0, 0.6 + 4 * (share - BOX_MARKED))
    else:
        sure = 1 - 0.4 * share / BOX_EMPTY
    return {"marked": marked, "ink": round(share, 3), "confidence": round(sure, 3)}


def _beside(page: Page | None, fields: list[FormField]) -> bool:
    """A mark next to the boxes that is not in any of them, such as a circled choice."""
    for f in fields if page else ():
        x0, y0, x1, y1 = page.pixels(f.bbox)
        for ids in page.loose:
            a, b, c, d = page._around(ids)
            if a < x1 + 14 and c > x0 - 14 and b < y1 + 10 and d > y0 - 10:
                return True
    return False


def _choice_value(pages, form, group, members) -> dict:
    options = [
        {"id": m.id, "key": m.key, "label": m.label}
        | _tick(pages.get(m.page), m)
        | _place(pages.get(m.page), m)
        for m in members
    ]
    first = members[0]
    marked = [o for o in options if o["marked"]]
    problems, value = [], [o["key"] for o in marked]
    if any(o["marked"] is None and o["page"] is None for o in options):
        status, value = "page_missing", None
    elif any(o["marked"] is None for o in options):
        status, value = "unreadable", None
        problems.append("faint_mark")
    elif group.exclusive and len(marked) > 1:
        status, value = "conflict", None
        problems.append("more_than_one_marked")
    elif group.exclusive:
        status, value = ("read", value[0]) if marked else ("empty", None)
    else:
        status = "read" if marked else "empty"
    if _beside(pages.get(first.page), members):
        problems.append("mark_beside_box")
    return {
        "id": group.id,
        "key": group.key,
        "label": group.label,
        "kind": "choice",
        "choose": "one" if group.exclusive else "any",
        "status": status,
        "raw": [o["key"] for o in marked],
        "value": value,
        "page": options[0]["page"],
        "form_page": options[0]["form_page"],
        "bbox": options[0]["bbox"],
        "method": "ink" if options[0]["page"] else None,
        "confidence": min(o["confidence"] for o in options),
        "problems": problems,
        "options": options,
    }


def _single_value(pages, field) -> dict:
    page = pages.get(field.page)
    problems = []
    if field.kind == "checkbox":
        tick = _tick(page, field)
        value, sure = tick["marked"], tick["confidence"]
        status = "empty" if value is False else "read" if value else "unreadable"
        if page and value is None:
            problems.append("faint_mark")
        if _beside(page, [field]):
            problems.append("mark_beside_box")
    else:
        value, sure, status = None, 0.0, "unreadable"
        if page:
            n = page.fields.index(field)
            area = int(page.stats[page.owner == n, 4].sum())
            if area < SIGNATURE_EMPTY:
                value, sure, status = "absent", 1.0, "empty"
            elif area >= SIGNATURE_PRESENT:
                value, sure, status = "present", 1.0, "read"
            else:
                problems.append("faint_marks")
                sure = 0.5
    return {
        "id": field.id,
        "key": field.key,
        "label": field.label,
        "kind": field.kind,
        "status": status if page else "page_missing",
        "raw": None,
        "value": value,
        **_place(page, field),
        "method": "ink" if page else None,
        "confidence": sure,
        "problems": problems,
    }


def _read_code(path, placement: Placement) -> tuple[Code | None, bool]:
    """The printed form code on a placed page, and whether something was there but unclear."""
    blank, given = placement.blank, placement.given
    if blank.code is None:
        return None, False
    if scan_resolution(path, given.number) is None:
        words = [
            Word(w.text, placement.to_blank(w.bbox))
            for w in digital_words(path, given.number, given.geometry)
        ]
        if code := find_code(words):
            return code, False
    x0, y0, x1, y1 = blank.code.bbox
    codes = []
    for grow, zoom in ((0.004, 1.5), (0.007, 2.0), (0.005, 3.0)):
        box = (max(0, x0 - 2 * grow), y0 - grow, min(1, x1 + 2 * grow), min(1, y1 + grow))
        text, _ = read_line(placement.warp(box, zoom))
        codes.append(find_code([Word(" ".join(text.split()), (0, 0.9, 1, 1))]))
    for code in codes:
        if code and code.same_as(blank.code):
            return code, False
    clear = {str(c) for c in codes}
    if len(clear) == 1 and codes[0]:
        return codes[0], False  # Read the same way every time, and not what the blank says.
    return None, True


def _refused(path, given: GivenPage, blanks: list[BlankPage]) -> str:
    """Why a page could not be matched to the form."""
    words = digital_words(path, given.number, given.geometry)
    code = find_code(words)
    if code is None:
        h = given.gray.shape[0]
        low = given.gray[int(h * 0.8) :]
        found = ocr_words(Image.fromarray(low))
        code = find_code(
            [
                Word(w.text, (w.bbox[0], 0.8 + w.bbox[1] / 5, w.bbox[2], 0.8 + w.bbox[3] / 5))
                for w in found
            ]
        )
    ours = [b.code for b in blanks if b.code]
    if code and any(code.same_as(o) for o in ours):
        return "cannot_be_aligned"
    if code and any(code.name == o.name for o in ours):
        return "other_revision"
    if code:
        return "other_form"
    return "not_recognised"


def extract(completed: str | Path, blank: str | Path, form: Form) -> dict:
    """Values of a completed copy, with everything that is doubtful about them."""
    if file_sha256(blank) != form.source_sha256:
        raise WrongForm(f"{Path(blank).name} is not the blank form this schema was made from.")
    blanks = load_blank(blank)
    sheets, placed, problems = [], {}, []
    for number, geometry in enumerate(geometries(completed)):
        given = GivenPage(completed, number, geometry)
        placement, score = recognise(blanks, given, number)
        sheet = {"page": number + 1, "form_page": None, "code": None, "problems": []}
        sheets.append(sheet)
        if placement is None:
            sheet |= {"status": _refused(completed, given, blanks), "match": round(score, 3)}
            continue
        code, unclear = _read_code(completed, placement)
        ours = placement.blank.code
        sheet |= {
            "status": "read",
            "form_page": placement.blank.number + 1,
            "code": str(code) if code else None,
            "match": round(placement.score, 3),
            "tilt": round(placement.tilt, 2),
            "scale": round(placement.scale, 3),
        }
        if code and ours and not code.same_as(ours):
            sheet["status"] = "other_revision" if code.name == ours.name else "other_form"
            continue
        if unclear or ours is None:
            sheet["problems"].append("revision_not_confirmed")
        page = Page(completed, placement, form)
        sheet["method"] = page.method
        if page.coarse:
            sheet["problems"].append("low_resolution")
        if changed := missing_print(placement.blank, page.dark):
            sheet["problems"].append("print_differs")
            sheet["differs_at"] = [[round(v, 4) for v in b] for b in changed]
        placed.setdefault(placement.blank.number, []).append((page, sheet))

    order = [s["form_page"] for s in sheets if s["status"] == "read"]
    if order != sorted(order):
        problems.append("pages_out_of_order")
    if any(s["status"] != "read" for s in sheets):
        problems.append("pages_not_read")
    missing = [n + 1 for n in range(form.page_count) if n not in placed]
    if missing:
        problems.append("pages_missing")
    repeated = {n: found for n, found in placed.items() if len(found) > 1}
    if repeated:
        problems.append("pages_repeated")
        for found in repeated.values():
            for _, sheet in found:
                sheet["problems"].append("repeated_page")

    values = _values({n: found[0][0] for n, found in placed.items()}, form, blanks)
    for n, found in repeated.items():
        for page, _ in found[1:]:
            again = _values({n: page}, form, blanks)
            _compare(values, again, n + 1)
    doubtful = {
        n + 1
        for n, found in placed.items()
        if any("revision_not_confirmed" in s["problems"] for _, s in found)
    }
    for v in values:
        if v["form_page"] in doubtful:
            v["problems"].append("revision_not_confirmed")

    loose = []
    for found in placed.values():
        for page, sheet in found:
            loose += _unmapped(page, sheet)
    code = next((b.code for b in blanks if b.code), None)
    return {
        "form": {
            "name": form.source_name,
            "code": f"{code.name} ({code.revision})" if code else None,
            "recognised": bool(placed),
            "problems": problems,
        },
        "pages": sheets,
        "missing_pages": missing,
        "values": values,
        "unmapped": loose,
    }


def _values(pages: dict[int, Page], form: Form, blanks: list[BlankPage]) -> list[dict]:
    apart = separate_blanks(blanks, form)
    groups = {g.id: g for g in form.groups}
    out, seen = [], set()
    for f in form.fields:
        if f.kind == "text":
            if f.continues and f.id not in apart:
                continue
            lines = [f] + [g for g in form.fields if g.continues == f.id and g.id not in apart]
            split = f.id in apart or any(g.continues == f.id and g.id in apart for g in form.fields)
            out.append(_text_value(pages, form, blanks, f, lines, split))
        elif f.group_id:
            if f.group_id not in seen:
                seen.add(f.group_id)
                out.append(_choice_value(pages, form, groups[f.group_id], form.members(f.group_id)))
        else:
            out.append(_single_value(pages, f))
    return out


def _compare(values: list[dict], again: list[dict], page: int) -> None:
    """Two copies of one page must say the same. If they do not, neither is chosen."""
    for v, w in zip(values, again):
        if v["form_page"] != page or w["status"] == "page_missing":
            continue
        if (v["status"], v["raw"], v["value"]) != (w["status"], w["raw"], w["value"]):
            seen = v.setdefault("candidates", [{k: v[k] for k in ("page", "raw", "value")}])
            seen.append({k: w[k] for k in ("page", "raw", "value")})
            v |= {"status": "conflict", "raw": None, "value": None}
            if "copies_differ" not in v["problems"]:
                v["problems"].append("copies_differ")


def _side_by_side(boxes: list[tuple]) -> list[tuple[int, int, int, int]]:
    """Join pieces that stand on one line, so that a remark is one item and not many."""
    out: list[tuple[int, int, int, int]] = []
    for box in sorted(boxes):
        for n, (a, b, c, d) in enumerate(out):
            level = min(d, box[3]) - max(b, box[1]) > 0.4 * min(d - b, box[3] - box[1])
            if level and box[0] - c < 8 * POINT:
                out[n] = (a, min(b, box[1]), max(c, box[2]), max(d, box[3]))
                break
        else:
            out.append(tuple(box))
    return out


def _unmapped(page: Page, sheet: dict) -> list[dict]:
    """Writing that is not in any mapped blank. It may change the contract, so it is listed."""
    found: list[tuple[str | None, tuple]] = []
    typed = [page.pixels(w.bbox) for w in page.stray]
    for box in _side_by_side(typed):
        inside = [w for w, b in zip(page.stray, typed) if b[0] >= box[0] and b[2] <= box[2]]
        inside = [w for w in inside if box[1] <= sum(page.pixels(w.bbox)[1::2]) / 2 <= box[3]]
        found.append((" ".join(w.text for w in inside), box))
    marks = []
    for ids in page.loose:
        a, b, c, d = page._around(ids)
        x, y = (a + c) / 2, (b + d) / 2
        if not any(p - 4 <= x <= r + 4 and q - 4 <= y <= s + 4 for p, q, r, s in typed):
            marks.append((a, b, c, d))
    for box in _side_by_side(marks):
        text, sure = read_line(page._crop(box, (5, 4), 1.5, erase=True))
        found.append((text if sure >= SURE or STAMP.match(text) else None, box))

    out = []
    for text, (a, b, c, d) in found:
        if text and STAMP.match(text) and (b < 0.06 * page.height or d > 0.94 * page.height):
            sheet.setdefault("stamps", []).append(text)
            continue
        box = (a / page.width, b / page.height, c / page.width, d / page.height)
        spot = {"page": page.number + 1, "text": text, "bbox": [round(float(v), 4) for v in box]}
        out.append(spot)
    if out:
        sheet["problems"].append("writing_outside_blanks")
    return out
