"""Show what was found: the form with each blank outlined and numbered."""

from __future__ import annotations

from pathlib import Path

from pypdf import PdfWriter
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas

from .fill import overlay
from .schema import Form

COLORS = {"text": (0.1, 0.35, 0.85), "checkbox": (0.0, 0.5, 0.2), "signature": (0.8, 0.4, 0.0)}


def preview(pdf: str | Path, form: Form, output: str | Path) -> None:
    writer = PdfWriter(clone_from=str(pdf))
    for number in sorted({f.page for f in form.fields}):

        def draw(canvas: Canvas, w: float, h: float, number: int = number) -> None:
            for f in form.fields:
                if f.page != number:
                    continue
                x0, y0, x1, y1 = f.bbox
                canvas.setStrokeColorRGB(*COLORS[f.kind])
                canvas.setLineWidth(0.7)
                canvas.rect(x0 * w, (1 - y1) * h, (x1 - x0) * w, (y1 - y0) * h)
                width = stringWidth(f.id, "Helvetica-Bold", 5.5) + 2
                # Checkbox tags go to the left so they do not hide the box or its caption.
                left = x0 * w - width if f.kind == "checkbox" else x0 * w
                canvas.setFillColorRGB(*COLORS[f.kind])
                canvas.rect(left, (1 - y0) * h - 6.5, width, 6.5, stroke=0, fill=1)
                canvas.setFillColorRGB(1, 1, 1)
                canvas.setFont("Helvetica-Bold", 5.5)
                canvas.drawString(left + 1, (1 - y0) * h - 5.2, f.id)

        overlay(writer, number, draw)
    with open(output, "wb") as stream:
        writer.write(stream)
