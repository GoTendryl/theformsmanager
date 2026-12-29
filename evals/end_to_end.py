"""Run detect and fill with networking blocked, and save pictures of the result.

Usage: python evals/end_to_end.py scan|flat|native FORM [PAGE], with PAGE counted from 0.
"""

import socket
import sys
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from run import form_path, scan

from formsmanager.analyze import analyze
from formsmanager.answers import questions
from formsmanager.fill import fill
from formsmanager.pdf import render
from formsmanager.preview import preview


def blocked(*args, **kwargs):
    raise RuntimeError("network access attempted")


socket.socket.connect = blocked
socket.create_connection = blocked
socket.getaddrinfo = blocked

HERE = Path(__file__).parent
mode, name, page = sys.argv[1], sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 0
source, out = form_path(name), HERE / "out" / f"e2e_{mode}_{name}"
out.parent.mkdir(exist_ok=True)
pdf = source
if mode == "scan":
    pdf = Path(f"{out}.pdf")
    scan(render(source, page, annotations=False)).save(pdf, resolution=200)
    page = 0
elif mode == "flat":
    pdf = Path(f"{out}.pdf")
    writer = PdfWriter()
    flat = PdfReader(source).pages[page]
    del flat["/Annots"]
    writer.add_page(flat)
    writer.write(pdf)
    page = 0

form = analyze(pdf)
form.save(f"{out}.schema.json")
preview(pdf, form, f"{out}_preview.pdf")
sample = {
    "date": "01/02/2026",
    "ssn": "123456789",
    "ein": "987654321",
    "number": "42",
    "phone": "555-0100",
}
fields = {f.id: f for f in form.fields}
answers = {}
for q in questions(form):
    if q["type"].startswith("choose"):
        answers[q["id"]] = q["options"][0]["id"]
    elif q["type"] == "yes_no":
        answers[q["id"]] = True
    else:
        f = fields[q["id"]]
        text = sample.get(q["type"], "Sample")
        if f.max_length or f.bbox[2] - f.bbox[0] < 0.08:
            text = "12345678901234567890"[: min(f.max_length or 2, 20)]
        answers[q["id"]] = text
fill(pdf, form, answers, f"{out}_filled.pdf")
render(f"{out}_filled.pdf", page, 130).save(f"{out}_filled.png")
render(f"{out}_preview.pdf", page, 130).save(f"{out}_preview.png")
print(
    mode,
    name,
    f"{len(form.fields)} fields, {len(form.groups)} groups, {len(answers)} answered, offline ok",
)
