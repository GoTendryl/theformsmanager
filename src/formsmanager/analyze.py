"""The reading half of the pipeline: PDF in, form schema out."""

from __future__ import annotations

from pathlib import Path

from .detect import detect
from .label import label_page
from .pdf import file_sha256, geometries, native_fields, render
from .schema import Form, FormField
from .text import read_words

DPI = 200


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
        if native:
            fields = [f for f in native if f.page == number]
            if not fields:
                continue
            image = render(path, number, DPI, annotations=False)
        else:
            image = render(path, number, DPI)
            fields = [
                FormField(
                    id=f"p{number + 1}_d{i}",
                    page=number,
                    bbox=d.bbox,
                    kind=d.kind,
                    confidence=round(d.confidence, 2),
                    source="detected",
                )
                for i, d in enumerate(detect(image, confidence), 1)
            ]
            if not fields:
                continue
        words = read_words(path, number, geometry, image)
        fields, groups = label_page(fields, words, geometry.size)
        form.fields += fields
        form.groups += groups

    _renumber(form)
    return Form.model_validate(form.model_dump())


def _renumber(form: Form) -> None:
    """Give short ids in reading order, which match the numbers on the preview."""
    groups = {}
    for n, f in enumerate(form.fields, 1):
        f.id = f"f{n}"
        if f.group_id:
            f.group_id = groups.setdefault(f.group_id, f"g{len(groups) + 1}")
    form.groups = [g for g in form.groups if g.id in groups]
    for g in form.groups:
        g.id = groups[g.id]
