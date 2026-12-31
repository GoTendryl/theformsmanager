"""Reading completed forms back, on a made-up two-page form."""

import json
import random

import numpy as np
import pytest
from PIL import Image
from pypdf import PdfReader, PdfWriter
from reportlab.pdfgen.canvas import Canvas
from typer.testing import CliRunner

from formsmanager.align import find_code
from formsmanager.cli import app
from formsmanager.extract import extract
from formsmanager.fill import WrongForm, fill, overlay
from formsmanager.normalise import normalise, words_to_number
from formsmanager.pdf import Word, file_sha256, render
from formsmanager.schema import Form, FormField, Group

W, H = 612, 792
WORDS = [
    "meadow",
    "lantern",
    "copper",
    "window",
    "basket",
    "thunder",
    "velvet",
    "harbor",
    "pencil",
    "orchard",
    "marble",
    "whisper",
    "saddle",
    "cinnamon",
    "puzzle",
    "feather",
    "glacier",
    "teapot",
    "ribbon",
    "compass",
    "walnut",
    "ferry",
    "blanket",
    "quartz",
]


def at(x0, y0, x1, y1):
    return x0 / W, y0 / H, x1 / W, y1 / H


def make_blank(path, revision="1/30", name="XX:DEMO", seed=1, ruled=True):
    """Blanks at the top, then paragraphs of nonsense for the pages to be recognised by."""
    c = Canvas(str(path), pagesize=(W, H))
    rng = random.Random(seed)

    def write(x, y, text):
        c.drawString(x, H - y, text)

    def rule(x0, x1, y):
        c.line(x0, H - y, x1, H - y)

    for page in range(2):
        c.setFont("Helvetica", 10)
        c.setLineWidth(0.6)
        if page == 0:
            write(60, 100, "Owner")
            rule(100, 300, 102)
            write(320, 100, "Dated")
            rule(355, 500, 102)
            write(60, 130, "Sum ($")
            rule(100, 250, 132)
            write(255, 130, ") Remarks")
            if ruled:
                rule(310, 550, 132)
                rule(60, 550, 152)
            write(60, 180, "Fee")
            rule(100, 250, 182)
            write(255, 180, "paid by Owner")
            rule(100, 250, 202)
            write(255, 200, "paid by Guest")
            for x, label in ((60, "Yes"), (120, "No")):
                c.rect(x, H - 231, 11, 11)
                write(x + 15, 230, label)
            c.rect(250, H - 231, 11, 11)
            write(265, 230, "Keep a copy")
            write(60, 262, "Signed")
            rule(100, 300, 264)
            rule(310, 400, 264)
        else:
            write(60, 100, "City")
            rule(100, 300, 102)
        for line in range(28):
            y = 310 + 15 * line
            write(60, y, " ".join(rng.choice(WORDS) for _ in range(12)))
        c.setFont("Helvetica", 8)
        write(40, 760, f"{name}-{page + 1} ({revision})")
        c.showPage()
    c.save()
    return path


def make_form(path):
    def f(id, box, kind="text", page=0, **more):
        return FormField(
            id=id, key=more.pop("key", id), page=page, bbox=at(*box), kind=kind, **more
        )

    return Form(
        source_name="demo.pdf",
        source_sha256=file_sha256(path),
        page_count=2,
        fields=[
            f("owner", (100, 88, 300, 102)),
            f("dated", (355, 88, 500, 102), value_type="date"),
            f("sum", (100, 118, 250, 132), value_type="number"),
            f("remarks", (310, 118, 550, 132)),
            f("remarks2", (60, 138, 550, 152), continues="remarks"),
            f("fee", (100, 168, 250, 182)),
            f("fee2", (100, 188, 250, 202), continues="fee"),
            f("yes", (60, 220, 71, 231), "checkbox", group_id="choice"),
            f("no", (120, 220, 131, 231), "checkbox", group_id="choice"),
            f("copy", (250, 220, 261, 231), "checkbox"),
            f("signed", (100, 244, 300, 264), "signature"),
            f("signed_on", (310, 244, 400, 264), value_type="date"),
            f("city", (100, 88, 300, 102), page=1),
        ],
        groups=[Group(id="choice", key="choice", exclusive=True)],
    )


REMARKS = "Deliver the brass telescope and both oak ladders before noon, then lock the side gate"
ANSWERS = {
    "owner": "Ada Lovelace",
    "dated": "March 5, 2027",
    "sum": "1,250.75",
    "remarks": REMARKS,
    "fee": "310.00",
    "fee2": "95.50",
    "choice": "no",
    "copy": True,
    "city": "Example Falls",
}


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    folder = tmp_path_factory.mktemp("demo")
    blank = make_blank(folder / "blank.pdf")
    form = make_form(blank)
    fill(blank, form, ANSWERS, folder / "done.pdf")
    return folder, blank, form


def draw_on(pdf, out, draw, page=0):
    writer = PdfWriter(clone_from=str(pdf))
    overlay(writer, page, lambda c, w, h: draw(c))
    writer.write(out)
    return out


def pages_of(out, *sources):
    writer = PdfWriter()
    for path, number in sources:
        writer.add_page(PdfReader(path).pages[number])
    writer.write(out)
    return out


def scan(pdf, out, tilt=1.5, scale=0.97, dpi=200):
    images = []
    for n in range(len(PdfReader(pdf).pages)):
        image = (
            render(pdf, n, dpi).convert("L").rotate(tilt, Image.Resampling.BICUBIC, fillcolor=255)
        )
        small = image.resize((int(image.width * scale), int(image.height * scale)))
        sheet = Image.new("L", image.size, 255)
        sheet.paste(small, (12, 20))
        noise = np.random.default_rng(n).normal(0, 5, (sheet.height, sheet.width))
        pixels = np.asarray(sheet, dtype=float) * 0.9 + 12 + noise
        images.append(Image.fromarray(pixels.clip(0, 255).astype("uint8")))
    images[0].save(out, save_all=True, append_images=images[1:], resolution=dpi)
    return out


def by_id(result):
    return {v["id"]: v for v in result["values"]}


def check_answers(result):
    v = by_id(result)
    assert not result["form"]["problems"] and not result["unmapped"]
    assert {i: v[i]["raw"] for i in ("owner", "sum", "fee", "fee2", "city")} == {
        i: ANSWERS[i] for i in ("owner", "sum", "fee", "fee2", "city")
    }
    assert v["dated"]["value"] == "2027-03-05" and v["sum"]["value"] == "1250.75"
    assert v["remarks"]["raw"] == REMARKS and len(v["remarks"]["lines"]) == 2
    assert v["choice"]["value"] == "no" and v["choice"]["status"] == "read"
    assert v["copy"]["value"] is True
    assert v["signed"]["value"] == "absent"
    # The map links these two, but the page prints words between them.
    assert v["fee"]["problems"] == v["fee2"]["problems"] == ["map_joins_separate_blanks"]


def test_digital_copy(demo):
    folder, blank, form = demo
    result = extract(folder / "done.pdf", blank, form)
    check_answers(result)
    assert {v["method"] for v in result["values"] if v["kind"] == "text"} == {"digital"}
    assert [p["code"] for p in result["pages"]] == ["XX:DEMO-1 (1/30)", "XX:DEMO-2 (1/30)"]


@pytest.mark.parametrize("tilt, scale, dpi", [(1.5, 0.97, 200), (-3, 0.94, 200), (0.5, 1, 150)])
def test_scanned_copy(demo, tilt, scale, dpi):
    folder, blank, form = demo
    result = extract(scan(folder / "done.pdf", folder / "scan.pdf", tilt, scale, dpi), blank, form)
    check_answers(result)
    assert {v["method"] for v in result["values"] if v["kind"] == "text"} == {"ocr"}


def test_untouched_blank_is_empty(demo):
    _, blank, form = demo
    result = extract(blank, blank, form)
    assert {v["status"] for v in result["values"]} == {"empty"}
    assert not any(v["problems"] for v in result["values"] if v["id"] not in ("fee", "fee2"))


def test_two_marks_are_a_conflict(demo):
    folder, blank, form = demo
    both = draw_on(
        folder / "done.pdf",
        folder / "both.pdf",
        lambda c: c.lines([(62, H - 229, 69, H - 222), (62, H - 222, 69, H - 229)]),
    )
    for copy in (both, scan(both, folder / "both-scan.pdf")):
        v = by_id(extract(copy, blank, form))["choice"]
        assert v["status"] == "conflict" and v["value"] is None and v["raw"] == ["yes", "no"]


def test_missing_swapped_and_foreign_pages(demo):
    folder, blank, form = demo
    done = folder / "done.pdf"
    result = extract(pages_of(folder / "one.pdf", (done, 1)), blank, form)
    assert result["missing_pages"] == [1] and "pages_missing" in result["form"]["problems"]
    v = by_id(result)
    assert v["owner"]["status"] == v["choice"]["status"] == v["signed"]["status"] == "page_missing"
    assert v["city"]["raw"] == "Example Falls"

    other = make_blank(folder / "other.pdf", name="XX:OTHER", seed=9)
    mixed = pages_of(folder / "mixed.pdf", (done, 1), (other, 0), (done, 0))
    result = extract(mixed, blank, form)
    assert [p["status"] for p in result["pages"]] == ["read", "other_form", "read"]
    assert set(result["form"]["problems"]) == {"pages_out_of_order", "pages_not_read"}
    assert by_id(result)["owner"]["raw"] == "Ada Lovelace"


def test_empty_and_upside_down_pages(demo):
    folder, blank, form = demo
    image = render(folder / "done.pdf", 0, 200).convert("L").rotate(180)
    white = Image.new("L", image.size, 255)
    image.save(folder / "turned.pdf", save_all=True, append_images=[white], resolution=200)
    result = extract(folder / "turned.pdf", blank, form)
    assert [p["status"] for p in result["pages"]] == ["read", "not_recognised"]
    assert by_id(result)["owner"]["raw"] == "Ada Lovelace"


@pytest.mark.parametrize(
    "text, want",
    [
        ("XX:DEMO-12 (1/30)", ("XX:DEMO", 12, "1/30")),
        ("XX:AB:DEMO-2 (1/30)", ("XX:AB:DEMO", 2, "1/30")),
        ("XX-DEMO (11/2030)", ("XX-DEMO", 1, "11/2030")),
        ("see (1/30)", None),
    ],
)
def test_form_codes(text, want):
    code = find_code([Word(text, (0.05, 0.95, 0.2, 0.97))])
    assert (code and (code.name, code.page, code.revision)) == want


def test_other_revision_is_not_read(demo):
    folder, blank, form = demo
    newer = make_blank(folder / "newer.pdf", revision="2/31")
    for copy in (newer, scan(newer, folder / "newer-scan.pdf")):
        result = extract(copy, blank, form)
        assert [p["status"] for p in result["pages"]] == ["other_revision"] * 2
        assert not result["form"]["recognised"]
        assert {v["status"] for v in result["values"]} == {"page_missing"}


def test_repeated_pages_that_disagree(demo):
    folder, blank, form = demo
    twice = pages_of(folder / "twice.pdf", (folder / "done.pdf", 0), (blank, 0), (blank, 1))
    result = extract(twice, blank, form)
    owner = by_id(result)["owner"]
    assert "pages_repeated" in result["form"]["problems"]
    assert owner["status"] == "conflict" and owner["raw"] is None
    assert [c["raw"] for c in owner["candidates"]] == ["Ada Lovelace", None]


def test_text_past_the_end_of_its_blank(demo):
    folder, blank, form = demo

    def draw(c):
        c.setFont("Helvetica", 9)
        c.drawString(250, H - 100, "Bartholomew")  # Ends a little past 300.
        c.drawString(110, H - 130, "123,456,789.00 or as agreed later in full")  # Far past 250.

    long = draw_on(blank, folder / "long.pdf", draw)
    for copy in (long, scan(long, folder / "long-scan.pdf")):
        v = by_id(extract(copy, blank, form))
        assert v["owner"]["raw"] == "Bartholomew" and not v["owner"]["problems"]
        assert v["sum"]["problems"] and v["sum"]["value"] is None


def test_doubtful_writing_is_reported(demo):
    folder, blank, form = demo

    def draw(c):
        c.setFont("Helvetica", 10)
        c.drawString(440, H - 262, "Initialed QZ")  # Outside every blank.
        c.drawString(102, H - 100, "Grace Hopper")
        c.setLineWidth(1)
        c.line(100, H - 97, 170, H - 97)
        text = c.beginText(360, H - 100)
        text.setTextRenderMode(3)  # In the text layer, but not to be seen.
        text.textOut("01/02/2027")
        c.drawText(text)

    result = extract(draw_on(blank, folder / "odd.pdf", draw), blank, form)
    v = by_id(result)
    assert "struck_through" in v["owner"]["problems"]
    assert "text_not_visible" in v["dated"]["problems"]
    assert " ".join(u["text"] for u in result["unmapped"]) == "Initialed QZ"
    assert "writing_outside_blanks" in result["pages"][0]["problems"]


def test_pictures_of_text_on_a_digital_page(demo):
    folder, blank, form = demo
    typed = draw_on(
        blank, folder / "typed.pdf", lambda c: c.drawString(103, H - 100, "Mary Shelley")
    )
    strip = render(typed, 0, 200).crop((280, 240, 560, 281))
    strip.save(folder / "strip.png")
    pasted = draw_on(
        blank,
        folder / "pasted.pdf",
        lambda c: c.drawImage(str(folder / "strip.png"), 100.8, H - 101.16, 100.8, 14.76),
    )
    owner = by_id(extract(pasted, blank, form))["owner"]
    assert owner["raw"] == "Mary Shelley" and owner["method"] == "ocr"


def test_signature_present(demo):
    folder, blank, form = demo

    def draw(c):
        c.setLineWidth(1.2)
        c.bezier(110, H - 260, 130, H - 230, 150, H - 280, 170, H - 250)
        c.bezier(170, H - 250, 180, H - 240, 200, H - 270, 220, H - 252)

    signed = draw_on(blank, folder / "signed.pdf", draw)
    v = by_id(extract(signed, blank, form))["signed"]
    assert v["value"] == "present" and v["raw"] is None


def test_paragraph_where_the_ruled_lines_are_gone(demo):
    """Other software drops the lines under a long answer and lets the text flow."""
    folder, blank, form = demo
    bare = make_blank(folder / "bare.pdf", ruled=False)

    def draw(c):
        c.setFont("Helvetica", 9)
        c.drawString(312, H - 125, "Deliver the telescope")
        c.drawString(62, H - 137, "before noon, then lock the gate")
        c.drawString(62, H - 149, "and leave the key inside.")

    done = draw_on(bare, folder / "flow.pdf", draw)
    for copy in (done, scan(done, folder / "flow-scan.pdf")):
        result = extract(copy, blank, form)
        remarks = by_id(result)["remarks"]
        assert remarks["raw"] == (
            "Deliver the telescope before noon, then lock the gate and leave the key inside."
        )
        x0, y0, x1, y1 = remarks["bbox"]  # Of the whole paragraph, not only its first line.
        assert x0 < 62 / W and y0 < 125 / H and x1 > 500 / W and y1 > 145 / H
        assert [p["status"] for p in result["pages"]] == ["read", "read"]


def test_signing_service_date_and_stamp(demo):
    folder, blank, form = demo

    def draw(c):
        c.setLineWidth(1.2)
        c.bezier(110, H - 260, 130, H - 230, 150, H - 280, 170, H - 250)
        c.setFont("Helvetica", 10)
        c.drawString(255, H - 256, "04/09/2027")  # Ends before the date blank starts.
        c.setFont("Helvetica", 6)
        c.drawString(12, H - 14, "Docusign Envelope ID: 0000-1111")

    signed = draw_on(blank, folder / "service.pdf", draw)
    for copy in (signed, scan(signed, folder / "service-scan.pdf", tilt=0.4, scale=1)):
        result = extract(copy, blank, form)
        v = by_id(result)
        assert v["signed_on"]["value"] == "2027-04-09" and v["signed"]["value"] == "present"
        assert not result["unmapped"] and "Envelope" in result["pages"][0]["stamps"][0]


def test_words_set_far_apart(demo):
    folder, blank, form = demo

    def draw(c):
        c.setFont("Courier-Bold", 8)
        for x, text in ((62, "1540"), (110, "North Hill Drive"), (330, "Lakeside"), (480, "55364")):
            c.drawString(x, H - 149, text)

    wide = draw_on(blank, folder / "wide.pdf", draw)
    remarks = by_id(extract(scan(wide, folder / "wide-scan.pdf"), blank, form))["remarks"]
    assert remarks["raw"] == "1540 North Hill Drive Lakeside 55364"


def test_command(demo):
    folder, blank, form = demo
    form.save(folder / "demo.schema.json")
    out = folder / "out.json"
    args = ["extract", str(folder / "done.pdf"), str(blank), str(folder / "demo.schema.json")]
    result = CliRunner().invoke(app, [*args, "-o", str(out)])
    assert result.exit_code == 0, result.output
    assert by_id(json.loads(out.read_text("utf-8")))["owner"]["raw"] == "Ada Lovelace"
    assert "Lovelace" not in result.output
    with pytest.raises(WrongForm):
        extract(folder / "done.pdf", folder / "done.pdf", form)


@pytest.mark.parametrize(
    "text, kind, want",
    [
        ("3/5/27", "date", "2027-03-05"),
        ("Sept. 9, 2026", "date", "2026-09-09"),
        ("2/30/2027", "date", None),
        ("Apri1 5, 2027", "date", None),
        ("$1,250", "money", "1250.00"),
        ("2.205", "money", None),
        ("2.205.63", "money", None),
        ("12,50", "money", None),
        ("6.125", "percent", "6.125"),
        ("6,125", "percent", None),
        ("(612) 555-0142", "phone", "+16125550142"),
        ("555-0142", "phone", None),
        ("  plain   text ", "text", "plain text"),
        ("12-3-45", "text", "12-3-45"),
    ],
)
def test_normalise(text, kind, want):
    assert normalise(text, kind)[1] == want


@pytest.mark.parametrize(
    "text, want",
    [
        ("Two Hundred Ten Thousand and 50/100", "210000.50"),
        ("One Million Four Hundred Five Thousand Six Dollars", "1405006.00"),
        ("Twenty Twenty", None),
        ("Forty Tree", None),
    ],
)
def test_amounts_in_words(text, want):
    assert words_to_number(text) == want


def test_amount_without_a_printed_dollar_sign(demo):
    """Such a blank holds money if the map calls it an amount or a fee, and otherwise a number."""
    folder, blank, form = demo
    form = form.model_copy(deep=True)
    done = draw_on(blank, folder / "fee.pdf", lambda c: c.drawString(102, H - 179, "174000"))
    for label, want in (("Funding fee paid by Owner", "174000.00"), ("Days to reply", "174000")):
        fee = next(f for f in form.fields if f.id == "fee")
        fee.label, fee.value_type = label, "number"
        assert by_id(extract(done, blank, form))["fee"]["value"] == want
