"""Everything that touches PDF coordinates.

The rest of the package uses fractions of the displayed page, origin top left. PDF user space has
its origin at the bottom left, ignores page rotation, and may be offset by the crop box.
"""

from __future__ import annotations

import ctypes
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


def _font(text, i: int) -> int | None:
    obj = pdfium.raw.FPDFText_GetTextObject(text, i)
    font = pdfium.raw.FPDFTextObj_GetFont(obj) if obj else None
    return ctypes.cast(font, ctypes.c_void_p).value if font else None


def _shifted_fonts(text) -> dict[int, int]:
    """Fonts whose text comes back as glyph numbers, with the shift that turns it into letters.

    This happens when a font was saved without a Unicode map. Glyphs usually keep the alphabet's
    order, so one constant repairs all of them. The space, glyph 3, gives such fonts away.
    """
    every = [pdfium.raw.FPDFText_GetUnicode(text, i) for i in range(text.count_chars())]
    if 3 not in every:
        return {}
    codes: dict[int, list[int]] = {}
    for i, code in enumerate(every):
        if code not in (10, 13, 32) and (font := _font(text, i)) is not None:
            codes.setdefault(font, []).append(code)
    shifts = {}
    for font, used in codes.items():
        total, used = len(used), [c for c in used if c < 0x60]
        if 3 in used and len(set(used)) > 12 and len(used) > 0.95 * total:
            shifts[font] = max(range(24, 33), key=lambda s: sum(chr(c + s) in COMMON for c in used))
    return shifts


COMMON = frozenset("etaoinsrhl")
LIGATURES = {"\u0182": "fi", "\xc4": "fi"}


def _char_box(text, i: int):
    """The character's line box. Some fonts declare absurd heights, so those are rebuilt."""
    left, bottom, right, top = text.get_charbox(i, loose=True)
    tight = text.get_charbox(i)
    if top - bottom > 30 and top - bottom > 4 * max(4.0, tight[3] - tight[1]):
        x, y = ctypes.c_double(), ctypes.c_double()
        if pdfium.raw.FPDFText_GetCharOrigin(text, i, x, y):
            em = max(8.0, min(14.0, right - left if right - left > 8 else 11.0))
            return left, y.value - 0.22 * em, right, y.value + 0.78 * em
    return left, bottom, right, top


def digital_characters(
    path: str | Path, page: int, geometry: PageGeometry
) -> list[tuple[str, BBox] | None]:
    """The page's own text layer, upright characters only. None marks a gap between words."""
    out: list[tuple[str, BBox] | None] = []
    with pdfium.PdfDocument(path) as doc:
        text = doc[page].get_textpage()
        shifted = _shifted_fonts(text)
        for i in range(text.count_chars()):
            code = pdfium.raw.FPDFText_GetUnicode(text, i)
            if shifted and code != 32 and code < 0x60 and (shift := shifted.get(_font(text, i))):
                code = 32 if code == 3 else code + shift
            ch = chr(code)
            if ch.isspace() or not ch.isprintable():
                out.append(None)
                continue
            angle = math.degrees(pdfium.raw.FPDFText_GetCharAngle(text, i))
            if abs((angle + geometry.rotation + 45) % 360 - 45) > 20:
                out.append(None)  # Sideways margin text would only confuse the labels.
                continue
            box = geometry.from_user(_char_box(text, i))
            out.append((LIGATURES.get(ch, ch) if shifted else ch, box))
    return out


def join_characters(
    characters: list[tuple[str, BBox] | None], size: tuple[float, float]
) -> list[Word]:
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

    for character in characters:
        if character is None:
            flush()
            continue
        ch, box = character
        if boxes:
            last = boxes[-1]
            height = max(last[3] - last[1], box[3] - box[1])
            aspect = size[1] / size[0]
            # Text placed by coordinates often has no space characters between words.
            if (
                abs(box[3] - last[3]) > height * 0.6
                or not (-height * aspect < box[0] - last[2] < height * aspect * 0.5)
                or (ch == "_") != (chars[-1] == "_")  # "(ii)____" is a word and a blank.
            ):
                flush()
        chars.append(ch)
        boxes.append(box)
    flush()
    return words


def digital_words(path: str | Path, page: int, geometry: PageGeometry) -> list[Word]:
    """Words from the page's own text layer. Empty for scans."""
    return join_characters(digital_characters(path, page, geometry), geometry.size)


def scan_resolution(path: str | Path, page: int) -> float | None:
    """Dots per inch of the image that covers most of the page, or None if none does.

    The text layer of such a page, if it has one, came from OCR and is not to be trusted.
    """
    with pdfium.PdfDocument(path) as doc:
        sheet = doc[page]
        area = sheet.get_width() * sheet.get_height()
        for obj in sheet.get_objects([pdfium.raw.FPDF_PAGEOBJ_IMAGE], max_depth=3):
            left, bottom, right, top = obj.get_bounds()
            covered = (right - left) * (top - bottom)
            if covered > 0.5 * area:
                across, down = obj.get_px_size()
                return 72 * math.sqrt(across * down / covered)
    return None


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
