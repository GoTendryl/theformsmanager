"""Work out what each blank is asking, using only the position of nearby text.

Distances are measured in points on the displayed page, so horizontal and vertical are comparable.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from statistics import median

from .pdf import Word
from .schema import BBox, FormField, Group

MAX_LABEL = 200
LEADER = re.compile(r"^[.\u2026_\-\u2013\u00b7\u2022]+$")
# Item numbers such as "5", "12a", "3a." or "b" sit between a question and its blank.
ITEM = re.compile(r"^\(?(\d{1,3}\s?(\(?[a-z]\)?){0,2}|[a-z])[.)]?\s?\$?$", re.IGNORECASE)
# A line that opens with its own item number starts a new question.
NEW_ITEM = re.compile(r"^\(?\d{1,3}[a-z]?[.)]?\s+\S")
SYMBOLS = re.compile(r"^[$%#|/\\\[\]{}()\u25a1\u2610\u25cb\u25b6\u25ba]+$")
SENTENCE_END = re.compile(r"[.:?!)]$")


@dataclass
class Segment:
    """A run of words with no large gap and no blank inside it."""

    text: str
    box: BBox
    leader: bool = False  # Followed by dots that lead the eye to a blank.

    @property
    def height(self) -> float:
        return self.box[3] - self.box[1]


def _scale(box: BBox, size: tuple[float, float]) -> BBox:
    return box[0] * size[0], box[1] * size[1], box[2] * size[0], box[3] * size[1]


def _union(a: BBox, b: BBox) -> BBox:
    return min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])


def _x_overlap(a: BBox, b: BBox) -> float:
    return min(a[2], b[2]) - max(a[0], b[0])


def _y_overlap(a: BBox, b: BBox) -> float:
    return min(a[3], b[3]) - max(a[1], b[1])


def _same_row(a: BBox, b: BBox) -> bool:
    return _y_overlap(a, b) > 0.5 * min(a[3] - a[1], b[3] - b[1])


def segments(words: list[Word], blanks: list[BBox], size: tuple[float, float]) -> list[Segment]:
    def in_blank(box: BBox) -> bool:
        cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        return any(b[0] < cx < b[2] and b[1] < cy < b[3] for b in blanks)

    rows: list[list[tuple[str, BBox]]] = []
    items = [(w.text, _scale(w.bbox, size)) for w in words]
    for text, box in sorted(items, key=lambda i: (i[1][1] + i[1][3]) / 2):
        if (
            len(text) > 1 and text[0] in "\u25a1\u2610\u25cb"
        ):  # OCR read the checkbox as a character.
            text, box = text[1:], (min(box[0] + box[3] - box[1], box[2] - 1), *box[1:])
        if SYMBOLS.match(text) or in_blank(box):
            continue
        for row in reversed(rows[-6:]):
            # Compare with the nearest word in the row, so a slightly tilted scan still lines up.
            near = min(row, key=lambda i: abs(i[1][0] - box[0]))[1]
            if _y_overlap(near, box) > 0.5 * max(1e-6, min(near[3] - near[1], box[3] - box[1])):
                row.append((text, box))
                break
        else:
            rows.append([(text, box)])

    out: list[Segment] = []
    for row in rows:
        row.sort(key=lambda i: i[1][0])
        current: Segment | None = None
        for text, box in row:
            if LEADER.match(text):
                if current:
                    current.leader = True
                continue
            text = re.sub(r"(?<=\w)[._]{3,}$", "", text)
            if current and not current.leader:
                gap = (
                    current.box[2],
                    min(current.box[1], box[1]),
                    box[0],
                    max(current.box[3], box[3]),
                )
                height = max(current.height, box[3] - box[1])
                width = gap[2] - gap[0]
                split = (
                    width > 0.9 * height
                    or any(_x_overlap(gap, b) > 0 and _same_row(gap, b) for b in blanks)
                    # A blank just above or below that starts here means a new column starts here.
                    or width > 0.4 * height
                    and any(
                        gap[0] - 0.3 * height < b[0] < gap[2] + 0.3 * height
                        and b[2] - b[0] > 2 * height
                        and -0.5 * height < max(b[1] - gap[3], gap[1] - b[3]) < 1.5 * height
                        for b in blanks
                    )
                )
                if not split:
                    current.text += " " + text
                    current.box = _union(current.box, box)
                    continue
            current = Segment(text, box)
            out.append(current)
    return out


@dataclass
class _Candidate:
    text: str
    cost: float
    side: str
    segment: Segment


class _Page:
    def __init__(self, fields: list[FormField], words: list[Word], size: tuple[float, float]):
        self.size = size
        self.fields = fields
        self.box = {f.id: _scale(f.bbox, size) for f in fields}
        self.blanks = list(self.box.values())
        self.segments = segments(words, self.blanks, size)
        heights = [s.height for s in self.segments]
        self.line = median(heights) if heights else 10.0
        self.claimed: set[int] = set()  # Segments already used as checkbox captions.

    def _clear(self, area: BBox, *ignore: BBox) -> bool:
        """No blank sits inside the area."""
        return not any(
            _x_overlap(area, b) > 1
            and _y_overlap(area, b) > 0.4 * min(area[3] - area[1], b[3] - b[1])
            for b in self.blanks
            if b not in ignore
        )

    def _nearest(self, start: Segment, test: Callable[[Segment], bool]) -> Segment | None:
        close = [
            s
            for s in self.segments
            if s is not start
            and test(s)
            and abs(s.box[0] - start.box[0]) < 1.5 * self.line
            and 0.7 < s.height / max(start.height, 1e-6) < 1.4
        ]
        return min(close, key=lambda s: abs(s.box[1] - start.box[1]), default=None)

    def _numbered(self, seg: Segment) -> bool:
        """An item number stands just left of this line."""
        return any(
            ITEM.match(s.text)
            and _same_row(s.box, seg.box)
            and 0 < seg.box[0] - s.box[2] < 4 * self.line
            for s in self.segments
        )

    def _leads_to_blank(self, seg: Segment, box: BBox) -> bool:
        """The text introduces a different blank, on its own row."""
        return any(
            b != box
            and _same_row(seg.box, b)
            and -0.5 * self.line < b[0] - seg.box[2] < 2 * self.line
            for b in self.blanks
        )

    def _paragraph(self, seg: Segment, up: bool) -> str:
        """Add the wrapped lines that belong to the same label."""
        parts, current = [seg.text], seg
        for _ in range(4):
            if up and (NEW_ITEM.match(current.text) or self._numbered(current)):
                break
            if up:
                other = self._nearest(
                    current,
                    lambda s, current=current: (
                        -0.5 * self.line < current.box[1] - s.box[3] < 0.7 * self.line
                    ),
                )
                joined = (
                    other
                    and not other.leader
                    and (
                        current.text[:1].islower()
                        or current.text[:1] in "(\"'"
                        or not SENTENCE_END.search(other.text)
                        and other.box[2] - other.box[0] > 0.7 * (current.box[2] - current.box[0])
                    )
                )
            else:
                other = self._nearest(
                    current,
                    lambda s, current=current: (
                        -0.5 * self.line < s.box[1] - current.box[3] < 0.7 * self.line
                    ),
                )
                joined = other and not current.leader and other.text[:1].islower()
            if not other or not joined or ITEM.match(other.text):
                break
            area = _union(other.box, current.box)
            if not self._clear(area):
                break
            parts.insert(0, other.text) if up else parts.append(other.text)
            current = other
        return " ".join(parts)

    def left(self, box: BBox) -> _Candidate | None:
        row = sorted(
            (
                s
                for s in self.segments
                if _same_row(s.box, box) and s.box[2] <= box[0] + self.line / 2
            ),
            key=lambda s: -s.box[2],
        )
        prefix, edge = "", box[0]
        for s in row[:4]:
            if not self._clear((s.box[2], s.box[1], edge, s.box[3]), box):
                break
            if ITEM.match(s.text):
                prefix, edge = prefix or s.text, s.box[0]
                continue
            gap = max(0.0, edge - s.box[2]) / self.line
            if s.leader or prefix:
                gap = -0.9
            elif s.text.endswith(":"):
                gap -= 0.5
            return _Candidate(self._paragraph(s, up=True), gap, "left", s)
        return None

    def right(self, box: BBox) -> _Candidate | None:
        row = [
            s for s in self.segments if _same_row(s.box, box) and s.box[0] >= box[2] - self.line / 2
        ]
        s = min(row, key=lambda s: s.box[0], default=None)
        if s is None or not self._clear((box[2], s.box[1], s.box[0], s.box[3]), box):
            return None
        gap = max(0.0, s.box[0] - box[2]) / self.line
        return _Candidate(self._paragraph(s, up=False), gap, "right", s)

    def vertical(self, box: BBox, above: bool) -> _Candidate | None:
        best = None
        for s in self.segments:
            # Small overlaps are normal: detected boxes often touch the caption.
            gap = box[1] - s.box[3] if above else s.box[1] - box[3]
            if not -0.6 * self.line < gap < 3 * self.line:
                continue
            overlap = _x_overlap(s.box, box)
            if overlap < 0.3 * min(s.box[2] - s.box[0], box[2] - box[0]):
                continue
            edge = (s.box[3], box[1]) if above else (box[3], s.box[1])
            between = (
                max(s.box[0], box[0]),
                edge[0],
                min(s.box[2], box[2]),
                max(edge[1], edge[0] + 1),
            )
            if not self._clear(between, box):
                continue
            cost = max(0.0, gap) / self.line
            # A caption belonging to this blank starts roughly where the blank does.
            if s.box[0] < box[0] - 2 * self.line and s.box[2] > box[2] + 2 * self.line:
                cost += 1.5
            cost += min(1.0, abs(s.box[0] - box[0]) / self.line / 4)
            if ITEM.match(s.text):
                cost += 3
            if id(s) in self.claimed or self._leads_to_blank(s, box):
                cost += 2
            if best is None or (cost, s.box[0]) < (best.cost, best.segment.box[0]):
                best = _Candidate("", cost, "above" if above else "below", s)
        if best:
            best.text = (
                self._paragraph(best.segment, up=above) if best.cost < 1.5 else best.segment.text
            )
        return best

    def label(self, field: FormField) -> _Candidate | None:
        box = self.box[field.id]
        if field.kind == "checkbox":
            options = [
                (self.right(box), 0.0),
                (self.left(box), 1.5),
                (self.vertical(box, True), 3.0),
            ]
        else:
            options = [
                (self.left(box), 0.4),
                (self.vertical(box, True), 0.0),
                (self.vertical(box, False), 0.8),
            ]
        found = []
        for candidate, bias in options:
            if candidate:
                candidate.cost += bias
                found.append(candidate)
        return min(found, key=lambda c: c.cost, default=None)


def _labels_on_left(page: _Page) -> set[str]:
    """Checkboxes in rows laid out as "Address [ ]  Phone [ ]", where text comes before the box."""
    boxes = [f for f in page.fields if f.kind == "checkbox"]
    result = set()
    for f in boxes:
        row = [g for g in boxes if _same_row(page.box[f.id], page.box[g.id])]
        row.sort(key=lambda g: page.box[g.id][0])
        after = page.right(page.box[row[-1].id])
        if (after is None or after.cost > 3) and page.left(page.box[row[0].id]):
            result.add(f.id)
    return result


def tidy(text: str) -> str:
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"(\s*\.){2,}\s*$", "", text).strip(" :_*\u2022")
    if len(text) > MAX_LABEL:
        text = text[: MAX_LABEL - 1].rsplit(" ", 1)[0] + "\u2026"
    return text


def value_type(label: str) -> str:
    # Judge by the start of the label; long ones mention many things in passing.
    head = label[:70].lower()
    for kind, pattern in (
        ("ssn", r"social security n|\bssn\b(?!/)"),
        ("ein", r"employer identification n|\bein\b"),
        ("email", r"e-?mail"),
        ("phone", r"\b(tele)?phone\b|\bfax\b"),
        ("date", r"\bdated?\b|\bdob\b|mm/dd"),
        ("number", r"\bamount\b|\btotal\b"),
    ):
        if re.search(pattern, head):
            return kind
    return "text"


def merge_cells(fields: list[FormField], size: tuple[float, float]) -> list[FormField]:
    """Join rows of one-character boxes into one field that remembers its cells."""
    texts = sorted((f for f in fields if f.kind == "text"), key=lambda f: f.bbox[0])
    used: set[str] = set()
    out = [f for f in fields if f.kind != "text"]
    for first in texts:
        if first.id in used:
            continue
        run = [first]
        for f in texts:
            a, b = _scale(run[-1].bbox, size), _scale(f.bbox, size)
            width, height = a[2] - a[0], a[3] - a[1]
            if (
                f.id not in used
                and f is not run[-1]
                and width < 1.6 * height
                and 0.6 < (b[2] - b[0]) / width < 1.6
                and _y_overlap(a, b) > 0.7 * height
                and -0.2 * width < b[0] - a[2] < 1.3 * width
            ):
                run.append(f)
        if len(run) < 4:
            out.append(first)
            used.add(first.id)
            continue
        used.update(f.id for f in run)
        box = run[0].bbox
        for f in run[1:]:
            box = _union(box, f.bbox)
        out.append(
            first.model_copy(
                update={
                    "bbox": box,
                    "cells": [(f.bbox[0], f.bbox[2]) for f in run],
                    "max_length": len(run),
                    "confidence": min(f.confidence for f in run),
                }
            )
        )
    # The detector often reports the whole strip as well as its cells; keep only the cells.
    strips = [f for f in out if f.cells]
    return [f for f in out if f.cells or not any(_same_strip(f, s) for s in strips)]


def _same_strip(field: FormField, strip: FormField) -> bool:
    a, b = field.bbox, strip.bbox
    shared = max(0.0, _x_overlap(a, b)) * max(0.0, _y_overlap(a, b))
    smaller = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return field.kind == "text" and shared > 0.6 * smaller


def reading_order(fields: list[FormField]) -> list[FormField]:
    """Top to bottom, then left to right within a row."""
    rows: list[list[FormField]] = []
    for f in sorted(fields, key=lambda f: (f.bbox[1] + f.bbox[3]) / 2):
        if rows and _y_overlap(rows[-1][0].bbox, f.bbox) > 0.5 * min(
            rows[-1][0].bbox[3] - rows[-1][0].bbox[1], f.bbox[3] - f.bbox[1]
        ):
            rows[-1].append(f)
        else:
            rows.append([f])
    return [f for row in rows for f in sorted(row, key=lambda f: f.bbox[0])]


def _column_above(page: _Page, field: FormField) -> FormField | None:
    """The blank directly on top of this one in a table: same edges, touching."""
    box = page.box[field.id]
    for other in page.fields:
        b = page.box[other.id]
        if (
            other.kind == field.kind == "text"
            and -0.5 * page.line < box[1] - b[3] < 0.8 * page.line
            and b[1] < box[1]
            and max(abs(b[0] - box[0]), abs(b[2] - box[2])) < page.line
        ):
            return other
    return None


def _group_checkboxes(page: _Page, sides: dict[str, _Candidate | None]) -> list[tuple[Group, list]]:
    boxes = [
        f
        for f in page.fields
        if f.kind == "checkbox" and not f.group_id and (c := sides.get(f.id)) and c.side == "right"
    ]
    parent = {f.id: f.id for f in boxes}

    def root(i: str) -> str:
        while parent[i] != i:
            i = parent[i]
        return i

    for i, a in enumerate(boxes):
        for b in boxes[i + 1 :]:
            p, q = page.box[a.id], page.box[b.id]
            size = max(p[3] - p[1], q[3] - q[1])
            column = abs(p[0] - q[0]) < size and 0 < abs(p[1] - q[1]) < 2.6 * page.line
            left, right = (a, b) if p[0] < q[0] else (b, a)
            caption = sides[left.id].segment.box
            gap = (caption[2], caption[1], page.box[right.id][0], caption[3])
            row = _same_row(p, q) and gap[2] - gap[0] < 12 * page.line and page._clear(gap)
            if column or row:
                parent[root(a.id)] = root(b.id)

    clusters: dict[str, list[FormField]] = {}
    for f in boxes:
        clusters.setdefault(root(f.id), []).append(f)

    captions = {id(c.segment) for c in sides.values() if c}
    result = []
    for members in clusters.values():
        if len(members) < 2:
            continue
        area = page.box[members[0].id]
        for f in members[1:]:
            area = _union(area, page.box[f.id])
        top = min((page.box[f.id] for f in members), key=lambda b: (b[1], b[0]))
        heading = page.left(top)
        if not heading or heading.cost > 6 or id(heading.segment) in captions:
            above = [
                s
                for s in page.segments
                if id(s) not in captions
                and not ITEM.match(s.text)
                and -0.5 * page.line < area[1] - s.box[3] < 2.5 * page.line
                and s.box[0] < area[0] + 3 * page.line
                and s.box[2] > area[0] - page.line
            ]
            near = max(above, key=lambda s: s.box[3], default=None)
            heading = near and _Candidate(
                page._paragraph(near, up=True), (area[1] - near.box[3]) / page.line, "above", near
            )
        group = Group(id="", label=tidy(heading.text) if heading else "")
        group.label_confidence = 0.6 if heading else 0.0
        names = {re.sub(r"\W.*", "", f.label.lower()) for f in members}
        group.exclusive = bool(
            re.search(
                r"\b(check|select|choose|mark|tick) (only )?one\b", group.label, re.IGNORECASE
            )
        ) or names in ({"yes", "no"}, {"male", "female"})
        result.append((group, members))
    return result


def label_page(
    fields: list[FormField], words: list[Word], size: tuple[float, float]
) -> tuple[list[FormField], list[Group]]:
    """Label one page's fields. Labels already supplied by the PDF are kept."""
    fields = reading_order(merge_cells([f.model_copy() for f in fields], size))
    page = _Page(fields, words, size)
    on_left = _labels_on_left(page)
    sides: dict[str, _Candidate | None] = {}
    for f in sorted(fields, key=lambda f: f.kind != "checkbox"):
        sides[f.id] = page.left(page.box[f.id]) if f.id in on_left else page.label(f)
        if f.kind == "checkbox" and sides[f.id]:
            page.claimed.add(id(sides[f.id].segment))
    for f in fields:
        candidate = sides[f.id]
        if not f.label:
            f.label = tidy(candidate.text) if candidate else ""
            f.label_confidence = (
                round(1 / (1 + 0.35 * max(0.0, candidate.cost)), 2) if f.label else 0.0
            )
            if ITEM.match(f.label):
                f.label_confidence = min(f.label_confidence, 0.2)
        if f.kind == "text":
            if f.source == "detected" and re.search(
                r"\bsign(ature| here)\b", f.label[:60], re.IGNORECASE
            ):
                f.kind = "signature"
            else:
                f.value_type = value_type(f.label)

    # Table rows below the first have no caption of their own, so they take their column's.
    for f in fields:
        side = sides[f.id]
        above = _column_above(page, f) if f.source != "manual" else None
        if above and above.label and (not f.label or side and side.side == "below"):
            base, _, row = above.label.partition(" (row ")
            f.label = f"{base} (row {int(row.rstrip(')')) + 1 if row else 2})"
            f.label_confidence = round(above.label_confidence * 0.8, 2)
            f.value_type = above.value_type
            sides[f.id] = None

    # Neighbours that share one caption, such as month / day / year, are parts of one answer.
    for i, f in enumerate(fields):
        parts = [f]
        for other in fields[i + 1 :]:
            same = (
                sides[f.id] and sides[other.id] and sides[f.id].segment is sides[other.id].segment
            )
            if same and f.kind == other.kind == "text" and _same_row(f.bbox, other.bbox):
                parts.append(other)
        if len(parts) > 1 and " (part " not in f.label and f.source == "detected":
            base = f.label
            for n, part in enumerate(parts, 1):
                part.label = f"{base} (part {n} of {len(parts)})"

    groups = []
    for group, members in _group_checkboxes(page, sides):
        group.id = f"{members[0].id}_group"
        for f in members:
            f.group_id = group.id
        groups.append(group)
    return fields, groups
