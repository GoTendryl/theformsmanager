"""Label forms laid out as numbered cells, such as "223 Street Suffix" over its boxes or blank.

The cell a blank sits in decides what it means. Its number is printed on the form for exactly this
purpose, so it is kept in the label.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from itertools import pairwise

from .label import label_page, tidy, value_type
from .pdf import Word, clip
from .schema import BBox, FormField, Group

NUMBER = re.compile(r"\d{3,4}")
ONE = re.compile(r"choose (?:only )?(?:1|one)\b|check one\b", re.IGNORECASE)
MIN_CELLS = 5


@dataclass
class Cell:
    number: str
    box: BBox  # The number itself, in points.
    right: float = 0.0
    bottom: float = 0.0
    title: str = ""
    notes_end: float = 0.0  # Where the printed heading stops.
    fields: list[FormField] = field(default_factory=list)

    @property
    def name(self) -> str:
        return tidy(f"{self.number} {self.title}")


def _rows(words: list[tuple[str, BBox]]) -> list[list[tuple[str, BBox]]]:
    rows: list[list[tuple[str, BBox]]] = []
    for word in sorted(words, key=lambda w: (w[1][1] + w[1][3]) / 2):
        middle = (word[1][1] + word[1][3]) / 2
        if rows and abs(middle - sum(rows[-1][0][1][1::2]) / 2) < 4:
            rows[-1].append(word)
        else:
            rows.append([word])
    return [sorted(r, key=lambda w: w[1][0]) for r in rows]


def find_cells(
    words: list[Word], rules: list[tuple[float, float, float]], size: tuple[float, float]
) -> list[Cell]:
    width, height = size
    text = [
        (w.text, (w.bbox[0] * width, w.bbox[1] * height, w.bbox[2] * width, w.bbox[3] * height))
        for w in words
    ]
    rows = _rows(text)
    cells: list[Cell] = []
    for row in rows:
        starts = [
            i
            for i, (t, b) in enumerate(row[:-1])
            if NUMBER.fullmatch(t)
            and 0 < row[i + 1][1][0] - b[2] < 25
            and not NUMBER.fullmatch(row[i + 1][0])
            and (i == 0 or b[0] - row[i - 1][1][2] > 3)
        ]
        # In "24 of 300 Main" a number is only a word; cells are numbered in step along a row.
        numbers = [int(row[i][0]) for i in starts]
        if any(b <= a or b - a > 20 for a, b in pairwise(numbers)):
            continue
        for k, i in enumerate(starts):
            last = k + 1 == len(starts)
            end = len(row) if last else starts[k + 1]
            right = width if last else row[end][1][0] - 2
            cell = Cell(row[i][0], row[i][1], right)
            title = row[i + 1 : end]
            wide = (n for n, (a, b) in enumerate(pairwise(title), 1) if b[1][0] - a[1][2] > 40)
            cell.title = " ".join(t for t, _ in title[: next(wide, None)])
            cells.append(cell)
    numbers = [int(c.number) for c in cells]
    if len(cells) < MIN_CELLS or sum(b > a for a, b in pairwise(numbers)) < 0.8 * len(cells) - 1:
        return []

    for cell in cells:
        x0, y0, _, y1 = cell.box
        reach = max(
            (r[2] for r in rules if r[0] < x0 + 30 and r[2] > x0 + 45 and r[1] > y1), default=width
        )
        cell.right = min(cell.right, reach)
        cell.bottom = min(
            (
                r[1]
                for r in rules
                if r[1] > y1 + 6 and r[0] < x0 + 30 and r[2] > x0 + 45 and r[2] - r[0] > 40
            ),
            default=height - 40,
        )
        cell.notes_end = max(
            (b[3] for t, b in text if x0 - 2 < b[0] < cell.right and y0 - 2 < b[1] < y1 + 4),
            default=y1,
        )
    return cells


def _option(tick: BBox, others: list[BBox], right: float, text: list[tuple[str, BBox]]) -> str:
    """The words from this box to the next one on its line."""
    middle = (tick[1] + tick[3]) / 2
    end = min((o[0] for o in others if o[0] > tick[2] and o[1] < middle < o[3]), default=right)
    line = [
        (b[0], b[2], t)
        for t, b in text
        if b[1] < middle < b[3]
        and tick[2] - 1 <= b[0]
        and b[2] <= end + 3
        and re.search(r"\w|[-\u2013+&/]", t)
    ]
    line.sort()
    stop = next((n for n, (a, b) in enumerate(pairwise(line), 1) if b[0] - a[1] > 15), None)
    return tidy(" ".join(t for _, _, t in line[:stop]))


def label_cells(
    fields: list[FormField],
    words: list[Word],
    size: tuple[float, float],
    cells: list[Cell],
) -> tuple[list[FormField], list[Group]]:
    width, height = size
    fields, groups = label_page(fields, words, size)
    box = {
        f.id: (f.bbox[0] * width, f.bbox[1] * height, f.bbox[2] * width, f.bbox[3] * height)
        for f in fields
    }
    for f in fields:
        x0, y0, x1, y1 = box[f.id]
        x, y = min((x0 + x1) / 2, x0 + 20), (y0 + y1) / 2
        inside = [c for c in cells if c.box[0] - 4 <= x < c.right + 1 and c.box[1] - 1 <= y]
        cell = max(inside, key=lambda c: c.box[1], default=None)
        if cell and y < cell.bottom + 1:
            cell.fields.append(f)

    text = [
        (w.text, (w.bbox[0] * width, w.bbox[1] * height, w.bbox[2] * width, w.bbox[3] * height))
        for w in words
    ]
    dropped: set[str] = set()
    added: list[FormField] = []
    for cell in cells:
        ticks = [f for f in cell.fields if f.kind == "checkbox"]
        blanks = [f for f in cell.fields if f.kind != "checkbox"]
        if ticks:
            for t in ticks:
                if option := _option(box[t.id], [box[o.id] for o in ticks], cell.right, text):
                    t.label, t.label_confidence = option, 1.0
            for f in blanks:  # Bare paper beside the options, except after "Other".
                x0, y0, _, y1 = box[f.id]
                before = [
                    t
                    for t in ticks
                    if box[t.id][0] < x0 and y0 - 2 < (box[t.id][1] + box[t.id][3]) / 2 < y1 + 2
                ]
                option = max(before, key=lambda t: box[t.id][0], default=None)
                if option and option.label.lower() == "other" and x0 - box[option.id][2] < 45:
                    f.label = f"{cell.name}: Other"
                    f.label_confidence = 0.9
                else:
                    dropped.add(f.id)
            group = Group(
                id=f"{ticks[0].id}_cell",
                label=cell.name,
                exclusive=bool(ONE.search(cell.title))
                or {t.label.lower() for t in ticks} <= {"yes", "no", "not disclosed", "n/a"},
                label_confidence=1.0,
            )
            for t in ticks:
                t.group_id = group.id
            groups.append(group)
            continue
        # The blank starts where the cell does; anything further right is an empty neighbour.
        own = [f for f in blanks if abs(box[f.id][0] - cell.box[0]) < 14] or blanks[:1]
        own = [f for f in own if box[f.id][3] - box[f.id][1] > 11][:1]
        dropped |= {f.id for f in blanks if f not in own}
        for f in own:
            f.label, f.label_confidence = cell.name, 1.0
            f.value_type = value_type(cell.title)
            f.kind = "signature" if "signature" in cell.title.lower() else "text"
        spot = clip(
            (
                (cell.box[0] + 1) / width,
                (cell.notes_end + 1) / height,
                (cell.right - 2) / width,
                (cell.bottom - 1) / height,
            )
        )
        if not own and spot and 8 < (spot[3] - spot[1]) * height < 80:
            added.append(
                FormField(
                    id=f"p{fields[0].page + 1}_c{cell.number}",
                    page=fields[0].page,
                    bbox=spot,
                    kind="text",
                    label=cell.name,
                    value_type=value_type(cell.title),
                    source="detected",
                    confidence=0.5,
                    label_confidence=1.0,
                )
            )

    kept = [f for f in fields if f.id not in dropped]
    for new in added:
        at = next((i for i, f in enumerate(kept) if f.bbox[1] > new.bbox[1] + 0.01), len(kept))
        kept.insert(at, new)
    used = {f.group_id for f in kept}
    return kept, [g for g in groups if g.id in used]
