"""Ruled lines, sentences with blanks in them, and numbered cells, on made-up pages."""

import numpy as np
import pytest
from reportlab.pdfgen.canvas import Canvas

from formsmanager.analyze import assign_keys
from formsmanager.answers import AnswerError, questions, resolve
from formsmanager.cells import find_cells, label_cells
from formsmanager.detect import Detection
from formsmanager.fill import fill
from formsmanager.marks import garbled, read_marks, reconcile
from formsmanager.pdf import Word, digital_words, file_sha256, geometries, render
from formsmanager.prose import label_prose
from formsmanager.schema import Form, FormField, Group

SIZE = (612, 792)


def at(x0, y0, x1, y1):
    return x0 / SIZE[0], y0 / SIZE[1], x1 / SIZE[0], y1 / SIZE[1]


def words(*placed):
    """Each (x, baseline y, text) becomes words of 5 points a letter."""
    out = []
    for x, y, text in placed:
        for part in text.split():
            out.append(Word(part, at(x, y - 9, x + 5 * len(part), y + 1)))
            x += 5 * len(part) + 4
    return out


def blank(id, *box, kind="text"):
    return FormField(id=id, page=0, bbox=at(*box), kind=kind)


@pytest.fixture
def ruled(tmp_path):
    path = tmp_path / "ruled.pdf"
    c = Canvas(str(path), pagesize=SIZE)
    c.drawString(60, 692, "Seller")
    c.setLineWidth(0.5)
    c.line(100, 690, 300, 690)
    c.rect(60, 640, 11, 11)
    c.drawString(75, 642, "Accept")
    c.save()
    return path


def test_detections_follow_the_drawn_marks(ruled):
    found = [
        Detection("text", at(104, 84, 290, 99), 0.9),  # A little off the line at y=102.
        Detection("text", at(340, 84, 540, 99), 0.5),  # Nothing is printed here.
        Detection("checkbox", at(58, 139, 73, 154), 0.9),
    ]
    geometry = geometries(ruled)[0]
    marks = read_marks(ruled, 0, geometry, found)
    text = digital_words(ruled, 0, geometry)
    out = reconcile(found, marks, text, render(ruled, 0, 150), geometry.size)

    assert sorted(d.kind for d in out) == ["checkbox", "text"]
    line = next(d for d in out if d.kind == "text").bbox
    assert np.allclose([line[0] * 612, line[2] * 612, line[3] * 792], [100, 300, 102], atol=1)
    box = next(d for d in out if d.kind == "checkbox").bbox
    assert np.allclose(np.array(box) * [612, 792, 612, 792], [60, 141, 71, 152], atol=1)


def test_missed_line_is_added(ruled):
    geometry = geometries(ruled)[0]
    marks = read_marks(ruled, 0, geometry, [])
    text = digital_words(ruled, 0, geometry)
    out = reconcile([], marks, text, render(ruled, 0, 150), geometry.size)
    assert [d.kind for d in out if d.kind == "text"] == ["text"]


def test_garbled_text_layer_is_noticed():
    good = words((60, 100, "Seller agrees to deliver the deed at closing"))
    bad = [Word(t, w.bbox) for t, w in zip(["#$%7", "&*(@", "!!^&", "~~`|", "<>?{"], good)]
    assert not garbled(good)
    assert garbled(bad)


def test_sentence_blanks_and_second_lines():
    fields, _ = label_prose(
        [blank("a", 160, 190, 550, 204), blank("b", 60, 210, 550, 224)],
        words((60, 202, "Legal description:"), (60, 250, "Seller warrants good title.")),
        SIZE,
    )
    first, second = fields
    assert first.label == "Legal description"
    assert second.continues == "a"


def test_stacked_yes_no_rows_stay_separate():
    boxes, text = [], []
    for n, (y, question) in enumerate(((200, "Any roof leaks?"), (220, "Any wall cracks?"))):
        text += [(60, y, question), (412, y, "Yes"), (482, y, "No")]
        boxes += [
            blank(f"y{n}", 400, y - 9, 410, y + 1, kind="checkbox"),
            blank(f"n{n}", 470, y - 9, 480, y + 1, kind="checkbox"),
        ]
    fields, groups = label_prose(boxes, words(*text), SIZE)
    assert len(groups) == 2
    assert all(g.exclusive for g in groups)
    assert [f.label for f in fields] == ["Yes", "No", "Yes", "No"]


def test_check_one_is_enforced_wherever_it_is_printed():
    def boxes(y):
        return [blank(f"{x}_{y}", x, y - 9, x + 10, y + 1, kind="checkbox") for x in (60, 200)]

    text = words(
        (60, 200, "Seller is:"),
        (440, 200, "(Check one.)"),  # At the end of the line above.
        (74, 220, "individual"),
        (214, 220, "business"),
        (74, 300, "SHALL"),
        (214, 300, "SHALL NOT"),
        (100, 312, "----------(Check one.)----------"),  # Starts well right of the first box.
    )
    fields = [blank("name", 120, 190, 430, 201), *boxes(220), *boxes(300)]
    _, groups = label_prose(fields, text, SIZE)
    assert len(groups) == 2
    assert all(g.exclusive for g in groups)
    assert groups[0].label == "Seller is" or groups[1].label == "Seller is"


def test_numbered_cells_name_what_is_in_them():
    text, rules, fields = [], [(20, 60, 590), (20, 220, 590)], []
    for n in range(4):
        y = 100 + 40 * n
        text += [(24, y - 28, f"{300 + 2 * n} Name{n}"), (304, y - 28, f"{301 + 2 * n} Pending{n}")]
        text += [(320, y - 10, "Yes"), (380, y - 10, "No")]
        rules.append((20, y, 590))
        fields += [
            blank(f"t{n}", 22, y - 20, 300, y - 2),
            blank(f"y{n}", 308, y - 19, 316, y - 11, kind="checkbox"),
            blank(f"n{n}", 368, y - 19, 376, y - 11, kind="checkbox"),
            blank(f"x{n}", 420, y - 20, 580, y - 2),  # Empty paper beside the options.
        ]
    placed = words(*text)
    cells = find_cells(placed, sorted(rules, key=lambda r: r[1]), SIZE)
    assert [c.number for c in cells] == [str(300 + n) for n in range(8)]

    out, groups = label_cells(fields, placed, SIZE, cells)
    assert [f.label for f in out if f.kind == "text"] == [
        f"{300 + 2 * n} Name{n}" for n in range(4)
    ]
    assert [g.label for g in groups] == [f"{301 + 2 * n} Pending{n}" for n in range(4)]
    assert all(g.exclusive for g in groups)


def test_prose_is_not_mistaken_for_cells():
    text = words(
        (60, 100, "Pay 300 dollars within 100 days"), (60, 120, "200 Main Street, unit 101 west")
    )
    assert find_cells(text, [], SIZE) == []


def make_form(path, fields, groups=()):
    form = Form(
        source_name=path.name,
        source_sha256=file_sha256(path),
        page_count=1,
        fields=list(fields),
        groups=list(groups),
    )
    assign_keys(form)
    return form


def test_answers_by_key(ruled):
    name = blank("f1", 100, 90, 300, 102)
    name.label = "Name of the Seller"
    yes, no = (blank(i, x, 141, x + 11, 152, kind="checkbox") for i, x in (("f2", 60), ("f3", 90)))
    yes.label, no.label, yes.group_id, no.group_id = "Yes", "No", "g1", "g1"
    form = make_form(ruled, [name, yes, no], [Group(id="g1", label="Accept?", exclusive=True)])

    assert [q["key"] for q in questions(form)] == ["name_seller", "accept"]
    given = resolve(form, {"name_seller": "Ada", "accept": "accept__no"})
    assert {f.id: v for f, v in given} == {"f1": "Ada", "f3": True}
    with pytest.raises(AnswerError, match="also answered"):
        resolve(form, {"f1": "Ada", "name_seller": "Grace"})


def test_long_answer_runs_onto_the_next_line(ruled, tmp_path):
    first, second = blank("f1", 100, 200, 300, 214), blank("f2", 100, 220, 300, 234)
    first.label, second.label, second.continues = "Terms", "Terms (line 2)", "f1"
    form = make_form(ruled, [first, second])
    out = tmp_path / "out.pdf"
    answer = "Seller leaves the shed, both benches and the garden tools for Buyer"
    fill(ruled, form, {"terms": answer}, out)
    placed = [w for w in digital_words(out, 0, geometries(out)[0]) if w.bbox[1] * 792 > 190]
    assert " ".join(w.text for w in placed) == answer
    assert {w.bbox[1] * 792 > 218 for w in placed} == {True, False}

    with pytest.raises(AnswerError, match="does not fit"):
        fill(ruled, form, {"terms": answer * 6}, tmp_path / "no.pdf")
