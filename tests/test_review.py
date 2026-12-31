"""Correcting and approving what was read."""

import json

import pytest

from formsmanager.review import BadReview, decide, left_to_check, reviewed, suggestions

from .test_server import finished, folders, running  # noqa: F401 - fixtures


def text(id="sum", raw="1.250", status="read", expected="money", problems=(), **more):
    return {
        "id": id,
        "key": id,
        "kind": "text",
        "status": status,
        "raw": raw,
        "value": None,
        "value_type": expected,
        "expected_type": expected,
        "problems": list(problems),
    } | more


def choice(choose="one", marked=("a", "b"), status="conflict"):
    return {
        "id": "pick",
        "key": "pick",
        "kind": "choice",
        "choose": choose,
        "status": status,
        "raw": list(marked),
        "value": None,
        "problems": ["more_than_one_marked"],
        "options": [{"key": k, "marked": k in marked} for k in "abc"],
    }


def after(value, action, answer=None):
    result = {"values": [value], "unmapped": []}
    out = reviewed(result, {value["id"]: decide(result, value["id"], action, answer)})
    return out["values"][0]


def test_a_correction_is_normalised_and_keeps_what_was_read():
    doubtful = text(problems=["dot_or_comma_unsure"], lines=[{"raw": "1.250"}])
    result = {"values": [doubtful], "unmapped": []}
    assert left_to_check(result) == 1
    v = after(doubtful, "correct", " 1,250 ")
    assert (v["raw"], v["value"], v["review"]["action"]) == ("1,250", "1250.00", "corrected")
    assert v["read_as"]["raw"] == "1.250" and "lines" not in v and v["read_as"]["lines"]
    assert left_to_check({"values": [v], "unmapped": []}) == 0
    assert doubtful["raw"] == "1.250" and "review" not in doubtful
    # Text that does not fit is kept as text, and an empty answer means an empty blank.
    odd = after(doubtful, "correct", "see rider")
    assert (odd["raw"], odd["value"]) == ("see rider", None)
    assert after(doubtful, "correct", "  ")["status"] == "empty"
    # Saving the same text again is an approval.
    assert after(doubtful, "correct", "1.250")["review"]["action"] == "approved"


def test_a_plain_text_blank_may_be_corrected_from_a_date_to_words():
    was_date = text(raw="May 1, 2027", expected="text", value="2027-05-01", value_type="date")
    v = after(was_date, "correct", "to be agreed")
    assert (v["value"], v["value_type"]) == ("to be agreed", "text")


def test_what_was_not_read_cannot_be_approved():
    for value in (choice(), text(raw=None, status="unreadable"), text(status="conflict")):
        with pytest.raises(BadReview, match="needs_an_answer"):
            after(value, "approve")
    assert after(text(raw=None, status="unreadable"), "correct", "")["status"] == "empty"
    assert after(text(status="page_missing"), "correct", "5")["value"] == "5.00"


def test_choices_boxes_and_signatures():
    v = after(choice(), "correct", "b")
    assert (v["status"], v["value"], v["raw"]) == ("read", "b", ["b"])
    assert [o["marked"] for o in v["options"]] == [False, True, False]
    assert after(choice(), "correct", None)["status"] == "empty"
    assert after(choice("any"), "correct", ["c", "a"])["value"] == ["a", "c"]
    box = {"id": "x", "key": "x", "kind": "checkbox", "status": "unreadable", "value": None}
    box |= {"raw": None, "problems": ["faint_mark"]}
    assert after(box, "correct", True)["status"] == "read"
    sign = box | {"kind": "signature"}
    assert after(sign, "correct", "absent")["value"] == "absent"
    for value, answer in (
        (choice(), "z"),
        (choice(), ["a"]),
        (choice("any"), "a"),
        (box, "yes"),
        (box, 1),
        (sign, True),
        (text(), 5),
        (text(), "x" * 6000),
    ):
        with pytest.raises(BadReview):
            after(value, "correct", answer)


def test_suggestions_are_whole_answers():
    assert suggestions(text(raw="983.000", other_readings=["983,000", "983"])) == ["983,000"]
    lines = [{"key": "a", "raw": "Lot 4"}, {"key": "b", "raw": "B1ock 2"}]
    two = text(raw="Lot 4 B1ock 2", lines=lines, other_readings={"b": ["Block 2"]})
    assert suggestions(two) == ["Lot 4 Block 2"]
    differ = text(raw=None, status="conflict", candidates=[{"raw": "5"}, {"raw": None}])
    assert suggestions(differ) == ["5"]


def test_review_and_approve_an_import(running, folders):  # noqa: F811
    pdf = (folders / "done.pdf").read_bytes()
    id = running("POST", "/api/imports?name=done.pdf", pdf)[1]["id"]
    path = f"/api/imports/{id}"
    item = finished(running, id)
    assert item["counts"]["check"] == 2 and item["approved"] is None

    def post(what, form="demo-form", **more):
        return running("POST", f"{path}/{what}", json.dumps({"form": form} | more))

    assert post("approval", approved=True) == (409, {"error": "not_all_checked"})
    assert post("review", form="other", value="fee", action="approve")[0] == 409
    assert post("review", value="nothing", action="approve")[0] == 409
    assert post("review", value="fee", action="approve")[1]["counts"]["check"] == 1
    assert post("review", value="fee", action="undo")[1]["counts"]["check"] == 2
    post("review", value="fee", action="approve")
    status, item = post("review", value="fee2", action="correct", answer="96.50")
    assert status == 200 and item["counts"]["check"] == 0
    draft = running("GET", f"{path}/values.json")[1]
    assert draft["approved"] is None

    assert post("approval", approved=True)[1]["approved"]
    assert post("review", value="fee", action="undo") == (409, {"error": "already_approved"})
    final = running("GET", f"{path}/values.json")[1]
    by = {v["id"]: v for v in final["values"]}
    assert final["approved"] and by["fee2"]["raw"] == "96.50"
    assert by["fee2"]["read_as"]["raw"] == "95.50" and "suggestions" not in by["fee"]
    on_disk = json.loads((running.imports.folder / id / "values.json").read_text("utf-8"))
    assert next(v for v in on_disk["values"] if v["id"] == "fee2")["raw"] == "95.50"

    assert post("approval", approved=False)[1]["approved"] is None
    # Reading it again starts over, as the decisions were about the old reading.
    running("POST", f"{path}/form", b'{"form": "demo-form"}')
    assert finished(running, id)["counts"]["check"] == 2
