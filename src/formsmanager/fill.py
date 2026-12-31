"""Write answers onto the original PDF. The original page content is never rebuilt."""

from __future__ import annotations

import io
from collections.abc import Callable
from pathlib import Path

from pypdf import PdfReader, PdfWriter, Transformation
from pypdf.generic import NameObject
from reportlab.lib.utils import simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from .answers import AnswerError, Answers, resolve
from .pdf import PageGeometry, file_sha256, on_state, qualified_name, widgets
from .schema import Form, FormField

MAX_SIZE = 11.0
MIN_SIZE = 6.0
PADDING = 2.0
LEADING = 1.15


class WrongForm(ValueError):
    pass


def overlay(writer: PdfWriter, number: int, draw: Callable[[Canvas, float, float], None]) -> None:
    """Draw on top of a page in displayed points, origin bottom left."""
    page = writer.pages[number]
    geometry = PageGeometry.of(page)
    width, height = geometry.size
    buffer = io.BytesIO()
    canvas = Canvas(buffer, pagesize=(width, height))
    draw(canvas, width, height)
    canvas.showPage()  # Keeps the page even if nothing was drawn.
    canvas.save()
    page.merge_transformed_page(
        PdfReader(buffer).pages[0], Transformation(geometry.matrix), expand=False
    )


def _load_font(path: str | Path | None) -> str:
    if path is None:
        return "Helvetica"
    name = f"Custom-{Path(path).stem}"
    pdfmetrics.registerFont(TTFont(name, str(path)))
    return name


def _supported(text: str, font: str) -> bool:
    if font == "Helvetica":
        try:
            text.encode("cp1252")
            return True
        except UnicodeEncodeError:
            return False
    glyphs = pdfmetrics.getFont(font).face.charToGlyph
    return all(ord(c) in glyphs for c in text if not c.isspace())


def _layout(text: str, font: str, width: float, height: float) -> tuple[float, list[str]] | None:
    """Largest size at which the text fits, wrapping only when the blank is tall enough."""
    size = min(MAX_SIZE, max(MIN_SIZE, height * 0.75))
    width -= 2 * PADDING
    while size >= MIN_SIZE:
        lines = text.split("\n")
        if any(pdfmetrics.stringWidth(line, font, size) > width for line in lines):
            lines = simpleSplit(text, font, size, width)
        fits_across = all(pdfmetrics.stringWidth(line, font, size) <= width for line in lines)
        # One line may rise slightly past the box: detected boxes are often a little short.
        needed = size * LEADING * len(lines) if len(lines) > 1 else size * 0.75
        if fits_across and needed <= height:
            return size, lines
        size -= 0.5
    return None


def _draw_text(
    canvas: Canvas, field: FormField, text: str, font: str, w: float, h: float
) -> str | None:
    """Draw one answer. Returns a problem description if it cannot be drawn whole."""
    x0, y0, x1, y1 = field.bbox
    left, bottom, width, height = x0 * w, (1 - y1) * h, (x1 - x0) * w, (y1 - y0) * h
    if not _supported(text, font):
        return "has characters this font lacks; pass a TrueType font that covers them"

    if field.cells:
        chars = text
        if len(chars) > len(field.cells):  # The form prints its own dashes.
            chars = "".join(c for c in text if c.isalnum())
        if len(chars) > len(field.cells):
            return f"is longer than the {len(field.cells)} boxes on the form"
        narrowest = min(b - a for a, b in field.cells) * w
        size = max(MIN_SIZE, min(MAX_SIZE, height * 0.75, narrowest * 1.2))
        canvas.setFont(font, size)
        for char, (a, b) in zip(chars, field.cells):
            canvas.drawCentredString((a + b) / 2 * w, bottom + (height - size * 0.72) / 2, char)
        return None

    if field.max_length and len(text) > field.max_length:
        return f"is longer than the {field.max_length} characters allowed"
    fitted = _layout(text, font, width, height)
    if fitted is None:
        return "does not fit in its blank, even at the smallest size"
    size, lines = fitted
    canvas.setFont(font, size)
    if len(lines) == 1:
        canvas.drawString(left + PADDING, bottom + (height - size * 0.72) / 2, lines[0])
    else:
        for n, line in enumerate(lines):
            canvas.drawString(left + PADDING, bottom + height - size * (0.95 + n * LEADING), line)
    return None


def _flow(
    values: list[tuple[FormField, str | bool]],
    form: Form,
    font: str,
    sizes: list[tuple[float, float]],
) -> list[tuple[FormField, str | bool]]:
    """Carry a long answer onto the lines printed below its blank for that purpose."""
    answered = {f.id for f, _ in values}
    out: list[tuple[FormField, str | bool]] = []
    for f, value in values:
        lines = [f] + [g for g in form.fields if g.continues == f.id and g.id not in answered]
        if f.kind != "text" or len(lines) == 1 or not _supported(str(value), font):
            out.append((f, value))
            continue
        words = str(value).split()
        for size in (10, 9, 8, 7, 6):
            rest, parts = words, []
            for line in lines:
                width = (line.bbox[2] - line.bbox[0]) * sizes[line.page][0] - 2 * PADDING
                n = len(rest)
                while n and pdfmetrics.stringWidth(" ".join(rest[:n]), font, size) > width:
                    n -= 1
                parts.append((line, " ".join(rest[:n])))
                rest = rest[n:]
            if not rest:
                out += [(line, text) for line, text in parts if text]
                break
        else:
            out.append((f, value))  # Too long even so; drawing it reports the problem.
    return out


def _draw_check(canvas: Canvas, field: FormField, w: float, h: float) -> None:
    x0, y0, x1, y1 = field.bbox
    cx, cy = (x0 + x1) / 2 * w, (1 - (y0 + y1) / 2) * h
    r = min((x1 - x0) * w, (y1 - y0) * h) * 0.32
    canvas.setLineWidth(max(0.8, r * 0.3))
    canvas.line(cx - r, cy - r, cx + r, cy + r)
    canvas.line(cx - r, cy + r, cx + r, cy - r)


def _fill_native(writer: PdfWriter, values: list[tuple[FormField, str | bool]]) -> None:
    form = writer._root_object["/AcroForm"].get_object()
    # XFA is a second copy of the form. Left in place, Acrobat would show it without the answers.
    if "/XFA" in form:
        del form["/XFA"]
    for number, page in enumerate(writer.pages):
        here = [(f, v) for f, v in values if f.page == number]
        texts = {f.native_name: v for f, v in here if f.kind == "text"}
        if texts:
            writer.update_page_form_field_values(page, texts, auto_regenerate=False)
        ticked = {(f.native_name, f.native_state) for f, v in here if v is True}
        for w in widgets(page) if ticked else ():
            name, state = qualified_name(w), on_state(w)
            if (name, state) in ticked and state:
                w[NameObject("/AS")] = NameObject(state)
                owner = w if "/T" in w or "/Parent" not in w else w["/Parent"].get_object()
                owner[NameObject("/V")] = NameObject(state)
            elif name in {n for n, _ in ticked}:
                w[NameObject("/AS")] = NameObject("/Off")
    writer.set_need_appearances_writer(True)


def fill(
    pdf: str | Path,
    form: Form,
    answers: Answers,
    output: str | Path,
    font: str | Path | None = None,
) -> None:
    """Fill the form, or raise AnswerError listing everything that could not be written."""
    if file_sha256(pdf) != form.source_sha256:
        raise WrongForm(f"{Path(pdf).name} is not the file this schema was made from.")
    if Path(output).resolve() == Path(pdf).resolve():
        raise ValueError("Choose an output file other than the original form.")
    values = resolve(form, answers)
    font_name = _load_font(font)
    writer = PdfWriter(clone_from=str(pdf))
    problems: list[str] = []

    native = [(f, v) for f, v in values if f.source == "native"]
    for f, v in native:
        if f.kind == "text" and f.max_length and len(v) > f.max_length:
            problems.append(f"{f.id}: is longer than the {f.max_length} characters allowed")
    drawn = [(f, v) for f, v in values if f.source != "native"]
    drawn = _flow(drawn, form, font_name, [PageGeometry.of(p).size for p in writer.pages])

    for number in sorted({f.page for f, _ in drawn}):

        def draw(canvas: Canvas, w: float, h: float, number: int = number) -> None:
            for f, v in drawn:
                if f.page != number:
                    continue
                if f.kind == "text":
                    if problem := _draw_text(canvas, f, v, font_name, w, h):
                        problems.append(f"{f.id}: {problem}")
                elif v:
                    _draw_check(canvas, f, w, h)

        overlay(writer, number, draw)

    if problems:
        raise AnswerError(problems)
    if native:
        _fill_native(writer, native)
    with open(output, "wb") as stream:
        writer.write(stream)
