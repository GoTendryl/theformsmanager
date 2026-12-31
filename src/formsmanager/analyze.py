"""The reading half of the pipeline: PDF in, form schema out."""

from __future__ import annotations

import re
from pathlib import Path

from .cells import find_cells, label_cells
from .detect import detect
from .label import label_page
from .marks import read_marks, reconcile
from .pdf import file_sha256, geometries, native_fields, render
from .prose import label_prose
from .schema import Form, FormField
from .text import read_words

PROSE_WORDS = 15  # Fewer than this and there is no running text to read.

DPI = 200
FILLER = frozenset(
    ["the", "a", "an", "of", "to", "in", "is", "are", "be", "by", "for", "and", "or", "that"]
)


def analyze(path: str | Path, confidence: float = 0.3, ignore_native: bool = False) -> Form:
    """Find and label every blank. Fields the PDF already declares are used when there are any."""
    pages = geometries(path)
    native, native_groups = ([], []) if ignore_native else native_fields(path)
    form = Form(
        source_name=Path(path).name,
        source_sha256=file_sha256(path),
        page_count=len(pages),
        groups=native_groups,
    )
    for number, geometry in enumerate(pages):
        prose, cells = False, []
        if native:
            fields = [f for f in native if f.page == number]
            if not fields:
                continue
            image = render(path, number, DPI, annotations=False)
        else:
            image = render(path, number, DPI)
            words = read_words(path, number, geometry, image)
            found = detect(image, confidence)
            marks = read_marks(path, number, geometry, found)
            found = reconcile(found, marks, words, image, geometry.size)
            drawn = len(marks.rules) + len(marks.boxes)
            cells = find_cells(words, marks.rules, geometry.size) if marks.tabular else []
            prose = drawn > 0 and not marks.tabular and len(words) >= PROSE_WORDS
            fields = [
                FormField(
                    id=f"p{number + 1}_d{i}",
                    page=number,
                    bbox=d.bbox,
                    kind=d.kind,
                    confidence=round(d.confidence, 2),
                    source="detected",
                )
                for i, d in enumerate(found, 1)
            ]
            if not fields:
                continue
        if native:
            words = read_words(path, number, geometry, image)
        if cells:
            fields, groups = label_cells(fields, words, geometry.size, cells)
        else:
            fields, groups = (label_prose if prose else label_page)(fields, words, geometry.size)
        form.fields += fields
        form.groups += groups

    _renumber(form)
    return Form.model_validate(form.model_dump())


def _renumber(form: Form) -> None:
    """Give short ids in reading order, which match the numbers on the preview."""
    groups = {}
    ids = {f.id: f"f{n}" for n, f in enumerate(form.fields, 1)}
    for f in form.fields:
        f.id = ids[f.id]
        f.continues = ids.get(f.continues)
        if f.group_id:
            f.group_id = groups.setdefault(f.group_id, f"g{len(groups) + 1}")
    form.groups = [g for g in form.groups if g.id in groups]
    for g in form.groups:
        g.id = groups[g.id]
    assign_keys(form)


def assign_keys(form: Form) -> None:
    """Readable names that say what a blank holds, so programs need not rely on its number."""
    used: set[str] = set()

    def slug(text: str, most: int) -> str:
        words = re.findall(r"[a-z0-9]+", re.sub(r"['\u2019]", "", text.lower()))
        return "_".join([w for w in words if w not in FILLER or len(words) == 1][:most])

    def unique(name: str) -> str:
        n, base = 1, name
        while name in used:
            n += 1
            name = f"{base}_{n}"
        used.add(name)
        return name

    groups = {}
    for g in form.groups:
        g.key = groups[g.id] = unique(slug(g.label, 7) or g.id)
    fields: dict[str, FormField] = {}
    lines: dict[str, int] = {}
    for f in form.fields:
        if f.group_id:
            f.key = unique(f"{groups[f.group_id]}__{slug(f.label, 5) or 'option'}")
        elif f.continues in fields:
            lines[f.continues] = lines.get(f.continues, 1) + 1
            f.key = unique(f"{fields[f.continues].key}__line_{lines[f.continues]}")
        else:
            f.key = unique(slug(f.label, 8) or f.id)
        fields[f.id] = f
