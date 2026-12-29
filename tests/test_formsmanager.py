import json

import numpy as np
import pytest
from PIL import ImageChops
from pydantic import ValidationError
from pypdf import PdfReader, PdfWriter
from pypdf.generic import RectangleObject
from reportlab.pdfgen.canvas import Canvas
from typer.testing import CliRunner

from formsmanager.answers import AnswerError, questions, resolve
from formsmanager.cli import app
from formsmanager.fill import WrongForm, fill
from formsmanager.label import label_page
from formsmanager.pdf import (
    PageGeometry,
    Word,
    digital_words,
    file_sha256,
    geometries,
    native_fields,
    render,
)
from formsmanager.schema import Form, FormField, Group

SIZE = (612, 792)


def make_pdf(path, rotation=0, crop=None):
    c = Canvas(str(path), pagesize=SIZE)
    c.drawString(100, 700, "Name")
    c.rect(150, 690, 200, 20)
    c.save()
    writer = PdfWriter(clone_from=str(path))
    if rotation:
        writer.pages[0].rotate(rotation)
    if crop:
        writer.pages[0].cropbox = RectangleObject(crop)
    writer.write(path)
    return path


def make_form(path, fields, groups=()):
    return Form(
        source_name=path.name,
        source_sha256=file_sha256(path),
        page_count=1,
        fields=list(fields),
        groups=list(groups),
    )


def text(id, bbox, **kw):
    return FormField(id=id, page=0, bbox=bbox, kind=kw.pop("kind", "text"), **kw)


def at(x0, y0, x1, y1):
    """Points from the top left to page fractions."""
    return x0 / SIZE[0], y0 / SIZE[1], x1 / SIZE[0], y1 / SIZE[1]


def line(content, x, y, height=10):
    words, out = content.split(), []
    for w in words:
        out.append(Word(w, at(x, y, x + 5 * len(w), y + height)))
        x += 5 * len(w) + 3
    return out


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_coordinates_round_trip(rotation):
    g = PageGeometry(10, 20, 410, 620, rotation)
    box = (0.1, 0.2, 0.3, 0.6)
    assert g.from_user(g.to_user(box)) == pytest.approx(box)


@pytest.mark.parametrize("crop", [None, (50, 100, 562, 742)])
@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_answer_lands_in_box_and_page_is_untouched(tmp_path, rotation, crop):
    pdf = make_pdf(tmp_path / "a.pdf", rotation, crop)
    g = geometries(pdf)[0]
    assert g.size == pytest.approx([v for v in render(pdf, 0, 72).size], abs=1.01)
    # Place the blank where the drawn rectangle appears, whichever way the page is turned.
    box = g.from_user((150, 690, 350, 710))
    form = make_form(pdf, [text("f1", box, cells=[]), text("f2", (0.4, 0.45, 0.8, 0.5))])
    fill(pdf, form, {"f2": "Hello"}, tmp_path / "out.pdf")
    before, after = render(pdf, 0, 144), render(tmp_path / "out.pdf", 0, 144)
    x0, y0, x1, y1 = ImageChops.difference(before, after).getbbox()
    w, h = before.size
    assert 0.4 <= x0 / w and x1 / w <= 0.8 and 0.45 <= y0 / h and y1 / h <= 0.5
    # Upright text is wider than tall.
    assert x1 - x0 > y1 - y0
    dark = np.asarray(before.convert("L")) < 128
    _, xs = np.nonzero(dark)
    assert xs.min() / w <= box[0] + 0.01 and box[2] - 0.01 <= max(xs) / w
    word = (
        next(x for x in digital_words(pdf, 0, g) if x.text.startswith("N"))
        if not rotation
        else None
    )
    if word:
        assert word.text == "Name" and word.bbox[2] < box[0]


def test_text_shrinks_wraps_or_fails_loudly(tmp_path):
    pdf = make_pdf(tmp_path / "a.pdf")
    form = make_form(pdf, [text("f1", at(100, 100, 200, 115)), text("f2", at(100, 200, 300, 260))])
    fill(pdf, form, {"f1": "somewhat longer answer", "f2": "many words " * 12}, tmp_path / "o.pdf")
    got = "".join(PdfReader(tmp_path / "o.pdf").pages[0].extract_text().split())
    assert "somewhatlongeranswer" in got and got.count("manywords") == 12
    with pytest.raises(AnswerError) as e:
        fill(pdf, form, {"f1": "secret " * 30}, tmp_path / "never.pdf")
    assert "f1" in str(e.value) and "secret" not in str(e.value)
    assert not (tmp_path / "never.pdf").exists()
    with pytest.raises(AnswerError, match="font"):
        fill(pdf, form, {"f1": "\u65e5\u672c"}, tmp_path / "never.pdf")


def test_one_character_boxes(tmp_path):
    pdf = make_pdf(tmp_path / "a.pdf")
    small = [
        text(f"d{i}", at(100 + i * 15, 100, 114 + i * 15, 118), source="detected") for i in range(9)
    ]
    small.append(text("strip", at(99, 99, 236, 119), source="detected"))
    fields, _ = label_page(small, line("Social security number", 100, 86), SIZE)
    assert len(fields) == 1 and len(fields[0].cells) == 9 and fields[0].value_type == "ssn"
    form = make_form(pdf, fields)
    fill(pdf, form, {fields[0].id: "123-45-6789"}, tmp_path / "o.pdf")
    words = digital_words(tmp_path / "o.pdf", 0, geometries(pdf)[0])
    digits = [w for w in words if w.text.isdigit()]
    assert "".join(w.text for w in digits) == "123456789"
    with pytest.raises(AnswerError):
        fill(pdf, form, {fields[0].id: "1234567890"}, tmp_path / "never.pdf")


def test_wrong_pdf_and_overwrite_refused(tmp_path):
    pdf, other = make_pdf(tmp_path / "a.pdf"), make_pdf(tmp_path / "b.pdf", 90)
    form = make_form(pdf, [text("f1", (0.1, 0.1, 0.5, 0.2))])
    with pytest.raises(WrongForm):
        fill(other, form, {}, tmp_path / "o.pdf")
    with pytest.raises(ValueError, match="other than the original"):
        fill(pdf, form, {}, pdf)


def test_labels_left_above_and_below():
    fields = [
        text("left", at(150, 100, 300, 112), source="detected"),
        text("above", at(100, 212, 300, 230), source="detected"),
        text("below", at(100, 300, 300, 315), source="detected"),
    ]
    words = line("Email address:", 80, 101) + line("City or town", 100, 200)
    words += line("Signature of applicant", 100, 317)
    got = {f.id: f for f in label_page(fields, words, SIZE)[0]}
    assert got["left"].label == "Email address" and got["left"].value_type == "email"
    assert got["above"].label == "City or town"
    assert got["below"].label == "Signature of applicant" and got["below"].kind == "signature"


def test_columns_are_not_run_together():
    fields = [text("a", at(100, 212, 200, 230)), text("b", at(202, 212, 300, 230))]
    words = line("Tax number if you", 116, 200) + line("Visa type", 206, 200)
    got = {f.id: f.label for f in label_page(fields, words, SIZE)[0]}
    assert got == {"a": "Tax number if you", "b": "Visa type"}


def test_checkbox_group():
    boxes = [
        text(f"c{i}", at(100, 100 + 16 * i, 110, 110 + 16 * i), kind="checkbox") for i in range(3)
    ]
    words = line("Filing status (check only one):", 90, 84)
    for i, name in enumerate(["Single", "Married", "Widowed"]):
        words += line(name, 114, 100 + 16 * i)
    fields, groups = label_page(boxes, words, SIZE)
    assert [f.label for f in fields] == ["Single", "Married", "Widowed"]
    assert groups[0].label == "Filing status (check only one)" and groups[0].exclusive
    assert {f.group_id for f in fields} == {groups[0].id}


def test_checkboxes_with_text_on_the_left():
    boxes = [
        text(f"c{i}", at(160 + 100 * i, 100, 170 + 100 * i, 110), kind="checkbox") for i in range(2)
    ]
    words = line("Address", 122, 100) + line("Phone", 230, 100)
    assert [f.label for f in label_page(boxes, words, SIZE)[0]] == ["Address", "Phone"]


def test_answers_are_checked(tmp_path):
    pdf = make_pdf(tmp_path / "a.pdf")
    box = {"kind": "checkbox", "group_id": "g1"}
    form = make_form(
        pdf,
        [
            text("f1", (0.1, 0.1, 0.2, 0.2), label="Yes", **box),
            text("f2", (0.3, 0.1, 0.4, 0.2), label="No", **box),
            text("f3", (0.1, 0.5, 0.4, 0.6), kind="signature"),
        ],
        [Group(id="g1", label="Citizen?", exclusive=True)],
    )
    assert [q["id"] for q in questions(form)] == ["g1"]
    assert resolve(form, {"g1": "yes"}) == [(form.fields[0], True)]
    for bad in ({"g1": ["f1", "f2"]}, {"g1": "maybe"}, {"nope": "x"}, {"f3": "Me"}, {"f1": "yes"}):
        with pytest.raises(AnswerError):
            resolve(form, bad)


def test_schema_mistakes_are_caught():
    with pytest.raises(ValidationError):
        text("f1", (0.5, 0.1, 0.4, 0.2))
    with pytest.raises(ValidationError):
        FormField(id="f1", page=0, bbox=(0, 0, 1, 1), kind="text", lable="typo")


def make_fillable(path):
    c = Canvas(str(path), pagesize=SIZE)
    c.acroForm.textfield(name="full_name", tooltip="Full name", x=150, y=690, width=200, height=20)
    c.acroForm.checkbox(name="agree", tooltip="I agree", x=150, y=650, size=14)
    c.acroForm.radio(name="size", value="S", x=150, y=600, size=14, tooltip="Small")
    c.acroForm.radio(name="size", value="L", x=200, y=600, size=14, tooltip="Large")
    c.showPage()
    c.save()
    return path


def test_fillable_pdf_stays_fillable(tmp_path):
    pdf = make_fillable(tmp_path / "n.pdf")
    fields, groups = native_fields(pdf)
    assert len(fields) == 4 and len(groups) == 1
    form = make_form(pdf, fields, groups)
    by_name = {f.native_name: f.id for f in fields}
    large = next(f.id for f in fields if f.native_state == "/L")
    fill(
        pdf,
        form,
        {by_name["full_name"]: "Ada", by_name["agree"]: True, groups[0].id: large},
        tmp_path / "o.pdf",
    )
    got = PdfReader(tmp_path / "o.pdf").get_fields()
    assert (
        got["full_name"]["/V"] == "Ada"
        and got["agree"]["/V"] != "/Off"
        and got["size"]["/V"] == "/L"
    )
    assert ImageChops.difference(render(pdf, 0), render(tmp_path / "o.pdf", 0)).getbbox()


def test_ask_resumes(tmp_path):
    pdf = make_pdf(tmp_path / "a.pdf")
    form = make_form(
        pdf,
        [text("f1", (0.1, 0.1, 0.5, 0.2), label="A"), text("f2", (0.1, 0.3, 0.5, 0.4), label="B")],
    )
    form.save(tmp_path / "s.json")
    out = tmp_path / "answers.json"
    out.write_text('{"f1": "kept"}')
    result = CliRunner().invoke(
        app, ["ask", str(tmp_path / "s.json"), "-o", str(out)], input="new\n"
    )
    assert result.exit_code == 0, result.output
    assert json.loads(out.read_text()) == {"f1": "kept", "f2": "new"}
