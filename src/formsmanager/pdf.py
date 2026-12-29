"""Everything that touches PDF coordinates.

The rest of the package uses fractions of the displayed page, origin top left. PDF user space has
its origin at the bottom left, ignores page rotation, and may be offset by the crop box.
"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image
from pypdf import PageObject, PdfReader
from pypdf.generic import IndirectObject

from .schema import BBox, FormField, Group


@dataclass(frozen=True)
class Word:
    text: str
    bbox: BBox


@dataclass(frozen=True)
class PageGeometry:
    """Visible area of a page in user space, plus its clockwise rotation."""

    left: float
    bottom: float
    right: float
    top: float
    rotation: int = 0

    @classmethod
    def of(cls, page: PageObject) -> PageGeometry:
        m, c = page.mediabox, page.cropbox
        left, bottom = max(m.left, c.left), max(m.bottom, c.bottom)
        right, top = min(m.right, c.right), min(m.top, c.top)
        if left >= right or bottom >= top:  # An unusable crop box is ignored by viewers.
            left, bottom, right, top = m.left, m.bottom, m.right, m.top
        return cls(float(left), float(bottom), float(right), float(top), page.rotation % 360)

    @property
    def size(self) -> tuple[float, float]:
        """Displayed width and height in points."""
        w, h = self.right - self.left, self.top - self.bottom
        return (h, w) if self.rotation in (90, 270) else (w, h)

    @property
    def matrix(self) -> tuple[float, float, float, float, float, float]:
        """Displayed points (origin bottom left) to user space, as a PDF matrix."""
        return {
            0: (1, 0, 0, 1, self.left, self.bottom),
            90: (0, 1, -1, 0, self.right, self.bottom),
            180: (-1, 0, 0, -1, self.right, self.top),
            270: (0, -1, 1, 0, self.left, self.top),
        }[self.rotation]

    def to_user(self, bbox: BBox) -> tuple[float, float, float, float]:
        """Fractions to a user space rectangle (left, bottom, right, top)."""
        a, b, c, d, e, f = self.matrix
        w, h = self.size
        pts = [(x * w, (1 - y) * h) for x, y in (bbox[:2], bbox[2:])]
        xs = [a * x + c * y + e for x, y in pts]
        ys = [b * x + d * y + f for x, y in pts]
        return min(xs), min(ys), max(xs), max(ys)

    def from_user(self, rect) -> BBox:
        """User space rectangle to fractions. The result may fall outside the page."""
        a, b, c, d, e, f = self.matrix
        w, h = self.size
        # The matrix is a pure rotation, so its inverse is its transpose.
        pts = [(rect[0] - e, rect[1] - f), (rect[2] - e, rect[3] - f)]
        xs = [(a * x + b * y) / w for x, y in pts]
        ys = [1 - (c * x + d * y) / h for x, y in pts]
        return min(xs), min(ys), max(xs), max(ys)


def clip(bbox: BBox) -> BBox | None:
    x0, y0, x1, y1 = (min(1.0, max(0.0, float(v))) for v in bbox)
    return (x0, y0, x1, y1) if x1 - x0 > 1e-4 and y1 - y0 > 1e-4 else None


def file_sha256(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def geometries(path: str | Path) -> list[PageGeometry]:
    return [PageGeometry.of(p) for p in PdfReader(path).pages]


def render(path: str | Path, page: int, dpi: int = 200, annotations: bool = True) -> Image.Image:
    with pdfium.PdfDocument(path) as doc:
        if annotations:
            doc.init_forms()
        return (
            doc[page]
            .render(scale=dpi / 72, draw_annots=annotations, may_draw_forms=annotations)
            .to_pil()
            .convert("RGB")
        )


def digital_words(path: str | Path, page: int, geometry: PageGeometry) -> list[Word]:
    """Words from the page's own text layer. Empty for scans."""
    words: list[Word] = []
    chars: list[str] = []
    boxes: list[BBox] = []

    def flush():
        if chars:
            box = clip(
                (
                    min(b[0] for b in boxes),
                    min(b[1] for b in boxes),
                    max(b[2] for b in boxes),
                    max(b[3] for b in boxes),
                )
            )
            if box:
                words.append(Word("".join(chars), box))
        chars.clear()
        boxes.clear()

    with pdfium.PdfDocument(path) as doc:
        text = doc[page].get_textpage()
        for i in range(text.count_chars()):
            ch = chr(pdfium.raw.FPDFText_GetUnicode(text, i))
            if ch.isspace() or not ch.isprintable():
                flush()
                continue
            angle = math.degrees(pdfium.raw.FPDFText_GetCharAngle(text, i))
            if abs((angle + geometry.rotation + 45) % 360 - 45) > 20:
                flush()  # Sideways margin text would only confuse the labels.
                continue
            box = geometry.from_user(text.get_charbox(i, loose=True))
            if boxes:
                last = boxes[-1]
                height = max(last[3] - last[1], box[3] - box[1])
                aspect = geometry.size[1] / geometry.size[0]
                # Text placed by coordinates often has no space characters between words.
                if abs(box[3] - last[3]) > height * 0.6 or not (
                    -height * aspect < box[0] - last[2] < height * aspect * 0.5
                ):
                    flush()
            chars.append(ch)
            boxes.append(box)
        flush()
    return words


def _inherited(obj, key):
    while obj is not None:
        if key in obj:
            return obj[key]
        obj = obj["/Parent"].get_object() if "/Parent" in obj else None
    return None


def qualified_name(obj) -> str:
    parts = []
    while obj is not None:
        if "/T" in obj:
            parts.append(str(obj["/T"]))
        obj = obj["/Parent"].get_object() if "/Parent" in obj else None
    return ".".join(reversed(parts))


def widgets(page: PageObject):
    for ref in page.get("/Annots") or []:
        obj = ref.get_object() if isinstance(ref, IndirectObject) else ref
        if obj is not None and obj.get("/Subtype") == "/Widget":
            yield obj


def on_state(widget) -> str | None:
    normal = (widget.get("/AP") or {}).get("/N")
    normal = normal.get_object() if normal is not None else {}
    if hasattr(normal, "get_data"):  # A single appearance stream has no states.
        return None
    return next((str(k) for k in normal if k != "/Off"), None)


def native_fields(path: str | Path) -> tuple[list[FormField], list[Group]]:
    """Fields the PDF already declares, in reading order as stored."""
    fields: list[FormField] = []
    reader = PdfReader(path)
    for number, page in enumerate(reader.pages):
        geometry = PageGeometry.of(page)
        for w in widgets(page):
            flags = int(_inherited(w, "/Ff") or 0)
            field_type = _inherited(w, "/FT")
            hidden = int(w.get("/F", 0)) & 0b10
            box = clip(geometry.from_user([float(v) for v in w["/Rect"]]))
            if box is None or hidden or flags & 1:  # Bit 1 marks a read-only field.
                continue
            state = None
            options: list[str] = []
            if field_type == "/Btn":
                if flags & (1 << 16):  # Push buttons hold no answer.
                    continue
                kind, state = "checkbox", on_state(w)
            elif field_type == "/Sig":
                kind = "signature"
            elif field_type in ("/Tx", "/Ch"):
                kind = "text"
                for o in _inherited(w, "/Opt") or []:
                    o = o.get_object()
                    options.append(str(o[0]) if isinstance(o, list) else str(o))
            else:
                continue
            limit = _inherited(w, "/MaxLen")
            fields.append(
                FormField(
                    id=f"p{number + 1}_f{len(fields) + 1}",
                    page=number,
                    bbox=box,
                    kind=kind,
                    label=" ".join(str(_inherited(w, "/TU") or "").split()),
                    required=bool(flags & 2),
                    source="native",
                    native_name=qualified_name(w),
                    native_state=state,
                    options=options,
                    max_length=int(limit) if limit else None,
                )
            )

    # Several checkboxes sharing one field name are one either/or question.
    groups: list[Group] = []
    names: dict[str, list[FormField]] = {}
    for f in fields:
        if f.kind == "checkbox":
            # Some tools write one question as name[0], name[1], ... with a different value each.
            names.setdefault(re.sub(r"\[\d+\]$", "", f.native_name or f.id), []).append(f)
    for members in names.values():
        if len(members) > 1 and len({f.native_state for f in members}) == len(members):
            group = Group(id=f"g{len(groups) + 1}", exclusive=True)
            groups.append(group)
            for f in members:
                f.group_id = group.id
    return fields, groups
