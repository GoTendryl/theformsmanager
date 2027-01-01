"""Making a client's record from an approved form. The form and the client are both made up."""

import json
import tomllib
from pathlib import Path

import pytest

from formsmanager.client import (
    BadMapping,
    Client,
    add_allowed,
    load_mapping,
    load_tables,
    make_record,
)
from formsmanager.extract import extract
from formsmanager.review import decide, reviewed

from .test_extract import demo, pages_of  # noqa: F401 - a fixture
from .test_server import finished, folders, running  # noqa: F401 - fixtures

DEAL = "123e4567-e89b-12d3-a456-426614174000"
COLUMNS = [
    ("deals", "id", "uuid", "NO", "gen_random_uuid()"),
    ("deals", "account_id", "uuid", "NO", None),
    ("deals", "price", "numeric", "NO", None),
    ("deals", "starts", "date", "NO", "CURRENT_DATE"),
    ("deals", "ends", "date", "YES", "(CURRENT_DATE + 30)"),
    ("deals", "stage", "text", "NO", "'draft'::text"),
    ("deals", "owner", "text", "YES", None),
    ("deals", "place", "text", "YES", None),
    ("deals", "keep_copy", "boolean", "NO", "false"),
    ("deals", "tags", "ARRAY", "YES", None),
    ("reminders", "id", "uuid", "NO", "gen_random_uuid()"),
    ("reminders", "deal_id", "uuid", "NO", None),
    ("reminders", "due", "date", "NO", None),
    ("reminders", "days", "integer", "YES", None),
]
MAPPING = """
[ask.account]
label = "Account"
[ask.role]
label = "Your role"
options = { seller = "Seller", guest = "Guest" }

[[stop]]
when = { copy = false }
reason = "Without a copy it cannot be used."

[[row]]
table = "deals"
database_fills = ["id"]
[row.columns]
account_id = { ask = "account" }
price = { field = "sum", same_as = "fee" }
starts = { field = "dated" }
ends = { empty = true }
stage = { guess = "Not confirmed.", pick = [
  { when = { signed = "filled" }, fixed = "done" },
  { when = { signed = "empty" }, fixed = "open" },
] }
owner = { pick = [
  { when = { "ask.role" = "seller", choice = "no" }, field = "owner" },
  { when = { "ask.role" = "guest", choice = "yes" }, field = "remarks" },
] }
place = { field = "city" }

[[row]]
name = "Reminder"
table = "reminders"
when = { choice = "no" }
link = { deal_id = "deals" }
database_fills = ["id"]
[row.columns]
due = { field = "dated", plus_days = "sum" }
"""
ANSWERS = {"account": DEAL.upper(), "role": "seller"}


def columns(rows=COLUMNS):
    names = ("table_name", "column_name", "data_type", "is_nullable", "column_default")
    return json.dumps([dict(zip(names, r)) for r in rows])


@pytest.fixture(scope="module")
def was_read(demo):  # noqa: F811
    folder, blank, form = demo
    return form, extract(folder / "done.pdf", blank, form)


@pytest.fixture
def make(was_read, tmp_path):
    """Makes the record, after changing answers on the form or parts of the mapping."""
    form, result = was_read
    (tmp_path / "columns.json").write_text(columns())

    def made(
        changes=(),
        answers=ANSWERS,
        result=result,
        approved="2027-01-01",
        allowed="",
        **on_form,
    ):
        text = MAPPING
        for old, new in changes:
            assert old in text
            text = text.replace(old, new)
        (tmp_path / "demo.toml").write_text(text, "utf-8")
        (tmp_path / "allowed.toml").write_text(allowed, "utf-8")
        tables = load_tables(tmp_path / "columns.json")
        add_allowed(tmp_path / "allowed.toml", tables)
        mapping = load_mapping(tmp_path / "demo.toml", form, tables)
        # The amount and the fee are made to agree, unless a test says otherwise.
        on_form = {"sum": "30", "fee": "$30.00"} | on_form
        reviews = {k: decide(result, k, "correct", a) for k, a in on_form.items()}
        final = {"approved": approved} | reviewed(result, reviews)
        return make_record("demo", final, mapping, tables, answers)

    return made


def test_a_record_holds_every_value_once_and_nothing_made_up(make):
    got = make()
    assert got["errors"] == []
    record = json.loads(got["text"])
    deal, reminder = record["rows"]
    assert deal == {
        "table": "deals",
        "values": {
            "account_id": DEAL,
            "price": 30,
            "starts": "2027-03-05",
            "ends": None,
            "stage": "open",
            "owner": "Ada Lovelace",
            "place": "Example Falls",
        },
    }
    assert reminder == {
        "table": "reminders",
        "values": {"due": "2027-04-04"},
        "new_id_of": {"deal_id": "deals"},
    }
    # Whatever has no column is there too: also what only decided something, or was compared.
    others = {v["key"]: v for v in record["other_values"]}
    assert set(others) == {"remarks", "fee", "fee2", "choice", "copy"}
    assert others["remarks"]["text"].endswith("then lock the side gate")
    assert (others["choice"]["value"], others["copy"]["text"]) == ("no", "Checked")
    assert got["warnings"] == [
        "Stage is a guess: “open”. Not confirmed.",
        "Keep copy is not given, so the client's database will fill in its own: false.",
    ]
    assert [q["name"] for q in got["questions"]] == ["account", "role"]
    assert got["digest"] == make()["digest"] != make(owner="Ada King")["digest"]


@pytest.mark.parametrize(
    ("on_form", "error"),
    [
        ({"sum": ""}, "Price is required, but “Sum” is empty on the form."),
        ({"dated": ""}, "Starts is required, but “Dated” is empty on the form."),
        ({"dated": "soon"}, "“Dated” says “soon”, which is not a date."),
        ({"fee": "$31.00"}, "“Sum” and “Fee” do not say the same amount."),
        ({"sum": "30.50", "fee": ""}, "“Sum” says “30.50”, which is not a whole number."),
        ({"copy": False}, "Without a copy it cannot be used."),
    ],
)
def test_what_is_missing_or_wrong_is_an_error(make, on_form, error):
    assert any(e.startswith(error) for e in make(**on_form)["errors"])


def test_answers_are_needed_and_checked(make):
    assert make(answers={})["errors"] == [
        "“Account” needs an answer.",
        "“Your role” needs an answer.",
    ]
    wrong = make(answers={"account": "12", "role": "cook"})["errors"]
    assert wrong[0].startswith("“Account” must be an id, such as")
    assert wrong[1] == "“Your role” has an answer that is not one of the choices."
    assert make(approved=None)["errors"] == ["This form is not approved yet."]


def test_optional_values_and_rows_can_be_left_out_openly(make):
    got = make(city="", choice=None, fee="thirty or so")
    assert got["errors"] == []
    record = json.loads(got["text"])
    assert [r["table"] for r in record["rows"]] == ["deals"]
    assert record["rows"][0]["values"]["place"] is None
    assert record["rows"][0]["values"]["owner"] is None
    for said in (
        "Place is left empty: “City” is empty on the form.",
        "Owner is left empty: nothing marked on the form says what it is.",
        "No box is marked for “Choice”, so nothing is added for it.",
        "“Fee” could not be compared with “Sum”. Check that they say the same.",
    ):
        assert said in got["warnings"]
    both = make([('"guest", choice = "yes"', '"seller", choice = "no"')])
    assert "Owner fits more than one place on the form." in both["errors"]


def test_missing_pages(make, demo, tmp_path):  # noqa: F811
    folder, blank, form = demo
    first = extract(pages_of(tmp_path / "1.pdf", (folder / "done.pdf", 0)), blank, form)
    got = make(result=first)
    assert got["errors"] == []
    assert (
        "Place is left empty: “City” is not known, as page 2 of the form is missing."
        in (got["warnings"])
    )
    assert "Not in this copy, so not in the record: form page 2." in got["warnings"]
    second = extract(pages_of(tmp_path / "2.pdf", (folder / "done.pdf", 1)), blank, form)
    second["values"] = [v | {"problems": []} for v in second["values"]]
    text = MAPPING
    (tmp_path / "demo.toml").write_text(text)
    tables = load_tables(tmp_path / "columns.json")
    mapping = load_mapping(tmp_path / "demo.toml", form, tables)
    final = {"approved": "2027-01-01"} | reviewed(second, {})
    errors = make_record("demo", final, mapping, tables, ANSWERS)["errors"]
    # Whether the form may be used, and whether there is a reminder, cannot be told.
    assert any(e.endswith("is missing, so this form cannot be used.") for e in errors)
    assert "Reminder: “Choice” is not known, as page 1 of the form is missing." in errors
    assert any(e.startswith("Price is required, but “Sum” is not known") for e in errors)


@pytest.mark.parametrize(
    ("old", "new", "problem"),
    [
        ('field = "city"', 'field = "town"', "the form has no blank town"),
        ('field = "city"', 'field = "remarks2"', "remarks2 is a further line of remarks"),
        ('field = "city"', 'field = "yes"', "yes is one box of choice"),
        ('field = "city"', 'field = "choice"', "choice is a choice, which does not fit"),
        ('field = "sum", same', 'field = "dated", same', "dated is a date, which does not fit"),
        ('field = "city"', 'filed = "city"', "Extra inputs are not permitted"),
        ('field = "city"', 'field = "city", ask = "account"', "needs exactly one of"),
        ("place =", "spot =", "the client has no column deals.spot"),
        ('table = "reminders"', 'table = "notes"', "the client has no table notes"),
        ("due = {", "days = { fixed = 1.5 }\ndue = {", "row.1.columns.days.fixed"),
        ("due = {", 'days = { fixed = "few" }\ndue = {', "'few' is not a whole number"),
        ("due =", "days =", "the client requires due, and nothing is given for it"),
        ("place =", "tags =", "columns of type ARRAY are not supported"),
        ("starts = { field", "id = { field", "id is given twice"),
        ('starts = { field = "dated" }', "starts = { empty = true }", "does not accept this one"),
        ('fills = ["id"]', 'fills = ["id", "owner"]', "the database has no default for owner"),
        ('= "deals" }', '= "reminders" }', "no earlier row always makes one for reminders"),
        ('ask = "account"', 'ask = "acount"', "there is no question ask.acount"),
        ('choice = "yes"', 'choice = "maybe"', "choice can only be yes, no"),
        ("copy = false", 'copy = "no"', "copy can only be True, False"),
        ('"guest", ch', '"cook", ch', "ask.role can only be seller, guest"),
        ("[ask.role]", "[ask.other]\nlabel = 'x'\n[ask.role]", "nothing uses this answer"),
        ("[ask.role]", "[ask.role", "is not valid TOML"),
    ],
)
def test_mistakes_in_a_mapping_are_found_when_it_is_loaded(make, old, new, problem):
    with pytest.raises(BadMapping) as e:
        make([(old, new)])
    assert any(problem in line for line in e.value.problems), e.value.problems


def test_only_words_the_client_accepts(make):
    fine = '[deals]\nstage = ["open", "done"]\nplace = ["Example Falls"]'
    assert make(allowed=fine)["errors"] == []
    assert make(allowed=fine, city="Elsewhere")["errors"] == [
        "Place is “Elsewhere”, but the client only accepts Example Falls."
    ]
    for allowed, problem in [
        ('[deals]\nstage = ["open"]', "the client does not accept 'done', only open"),
        ('[deals]\nstages = ["open"]', "allowed.toml, deals.stages: the client has no such column"),
        ('[deals]\nstage = "open"', "allowed.toml, deals.stage: needs a list of words"),
        ("deals = 1", "allowed.toml, deals: needs a list of words"),
        ("[deals", "allowed.toml cannot be read"),
    ]:
        with pytest.raises(BadMapping) as e:
            make(allowed=allowed)
        assert problem in str(e.value)


def test_the_mapping_in_the_tests_is_what_it_seems():
    assert tomllib.loads(MAPPING)["row"][1]["when"] == {"choice": "no"}


@pytest.fixture
def client(running, tmp_path):  # noqa: F811
    folder = tmp_path / "client"
    (folder / "mappings").mkdir(parents=True)
    (folder / "columns.json").write_text(columns())
    mapping = MAPPING.replace(', same_as = "fee"', "")
    (folder / "mappings" / "demo-form.toml").write_text(mapping, "utf-8")
    running.imports.client = Client(folder, running.imports.library)
    return folder


def test_preview_and_save_in_the_app(running, folders, client):  # noqa: F811
    pdf = (folders / "done.pdf").read_bytes()
    _, item = running("POST", "/api/imports?name=My%20deal.pdf", pdf)
    item = finished(running, item["id"])
    path = f"/api/imports/{item['id']}"
    assert item["has_mapping"] is True

    def post(what, **body):
        return running("POST", f"{path}/{what}", json.dumps({"form": "demo-form"} | body))

    assert post("record", answers=ANSWERS) == (409, {"error": "not_approved"})
    post("review", value="sum", action="correct", answer="30")
    for v in running("GET", path)[1]["result"]["values"]:
        if v["problems"] and not v["review"]:
            post("review", value=v["id"], action="approve")
    assert post("approval", approved=True)[0] == 200

    assert post("record", answers=[])[0] == 400
    assert post("record", answers={"account": 5})[0] == 400
    assert post("record", form="other", answers={}) == (409, {"error": "reading_changed"})
    _, bad = post("record", answers={})
    assert bad["errors"] and bad["digest"]
    assert post("record", answers={}, save=bad["digest"]) == (409, {"error": "record_has_errors"})
    status, shown = post("record", answers=ANSWERS)
    # The correction is used, and not what was read at first.
    assert (status, shown["errors"]) == (200, [])
    assert json.loads(shown["text"])["rows"][0]["values"]["price"] == 30
    saved = f"{path}/client-record.json"
    assert running("GET", saved)[0] == 404  # Looking at it writes nothing.
    assert post("record", answers=ANSWERS, save="0" * 64) == (409, {"error": "record_changed"})
    assert running("GET", saved)[0] == 404
    assert post("record", answers=ANSWERS, save=shown["digest"])[0] == 200
    file = running.imports.folder / item["id"] / "client-record.json"
    assert file.read_bytes() == shown["text"].encode()
    assert running("GET", saved) == (200, json.loads(shown["text"]))

    # A mapping can be edited while the app is running. Mistakes are told, not hidden.
    toml: Path = client / "mappings" / "demo-form.toml"
    toml.write_text(toml.read_text("utf-8").replace('"city"', '"town"'), "utf-8")
    _, broken = post("record", answers=ANSWERS)
    assert broken["text"] is None and "the form has no blank town" in broken["errors"][0]

    assert post("approval", approved=False)[0] == 200
    assert not file.exists() and running("GET", saved)[0] == 404


def test_forms_without_a_mapping_and_maps_that_changed(running, client, was_read):  # noqa: F811
    assert running.imports.client.forms() == ["demo-form"]
    result = {"approved": "2027-01-01"} | reviewed(was_read[1], {})
    client = running.imports.client
    assert "no map of a form" in client.record("strange", result, {})["errors"][0]
    assert client.record("demo-form", result, ANSWERS)["text"]
    older = result | {"values": result["values"][1:]}
    assert client.record("demo-form", older, ANSWERS)["errors"] == [
        "Our map of this form has changed since it was read. Import the file again."
    ]
