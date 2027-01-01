"""Turns an approved form into the client's own columns, by a mapping file written by hand.

Nothing here sends anything, and nothing is guessed: what is missing or does not fit is reported.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import tomllib
import uuid
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Literal, NamedTuple

from pydantic import Field, ValidationError, model_validator

from . import normalise
from .library import Library, title
from .schema import Form, _Strict

COLUMNS = "columns.json"
ALLOWED = "allowed.toml"
ASK = "ask."  # In a condition, "ask.side" is an answer and "side" would be a blank on the form.
INTEGERS = ("smallint", "integer", "bigint")
KINDS = {
    "text": "text",
    "character varying": "text",
    "numeric": "number",
    "date": "date",
    "boolean": "yes or no",
    "uuid": "id",
} | dict.fromkeys(INTEGERS, "whole number")
EXAMPLES = {
    "number": "a number",
    "date": "a date",
    "yes or no": "yes or no",
    "id": "an id, such as 123e4567-e89b-12d3-a456-426614174000",
    "whole number": "a whole number",
}
When = dict[str, str | bool]


class BadMapping(ValueError):
    """The mapping or the client's columns cannot be used. One line for each problem."""

    def __init__(self, problems: list[str]):
        super().__init__("\n".join(problems))
        self.problems = problems


class Case(_Strict):
    when: When = Field(min_length=1)
    field: str | None = None
    fixed: str | int | bool | None = None

    @model_validator(mode="after")
    def _one(self):
        if (self.field is None) == (self.fixed is None):
            raise ValueError("needs either field or fixed")
        return self


class Source(_Strict):
    """Where the value of one column comes from."""

    field: str | None = None
    ask: str | None = None
    fixed: str | int | bool | None = None
    pick: list[Case] | None = Field(default=None, min_length=1)
    empty: Literal[True] | None = Field(
        default=None, description="Sent as empty, so that the database does not fill it in"
    )
    same_as: str | None = Field(default=None, description="A blank with the same amount in words")
    plus_days: str | None = Field(default=None, description="A blank with days to add to the date")
    guess: str | None = Field(default=None, description="Not confirmed by the client yet, and why")

    @model_validator(mode="after")
    def _one(self):
        ways = (self.field, self.ask, self.fixed, self.pick, self.empty)
        if sum(w is not None for w in ways) != 1:
            raise ValueError("needs exactly one of field, ask, fixed, pick and empty")
        if (self.same_as or self.plus_days) and self.field is None:
            raise ValueError("same_as and plus_days only go with field")
        return self


class Question(_Strict):
    """Something a person has to say, because it is not on the form."""

    label: str
    options: dict[str, str] = Field(default={})


class Stop(_Strict):
    when: When = Field(min_length=1)
    reason: str


class Row(_Strict):
    table: str
    name: str = ""
    when: When = Field(default={})
    columns: dict[str, Source]
    link: dict[str, str] = Field(
        default={}, description="Column to the table whose new id it holds"
    )
    database_fills: list[str] = Field(default=[], description="Defaults that are fine as they are")


class Mapping(_Strict):
    ask: dict[str, Question] = Field(default={})
    stop: list[Stop] = Field(default=[])
    row: list[Row] = Field(min_length=1)


class Column(NamedTuple):
    type: str
    nullable: bool
    default: str | None
    allowed: tuple[str, ...] = ()  # The only words it accepts, if the client has said so.


Tables = dict[str, dict[str, Column]]


class Blank(NamedTuple):
    kind: str
    type: str
    options: tuple[str, ...] = ()


def _blanks(form: Form) -> tuple[dict[str, Blank], dict[str, str]]:
    """What has a value of its own, by key, and what the other keys in the map are part of."""
    whole, part = {}, {}
    fields = {f.id: f for f in form.fields}
    groups = {g.id: g for g in form.groups}
    for f in form.fields:
        key = f.key or f.id
        if f.continues:
            first = fields[f.continues]
            part[key] = f"a further line of {first.key or first.id}"
        elif f.group_id:
            group = groups[f.group_id]
            part[key] = f"one box of {group.key or group.id}"
        else:
            whole[key] = Blank(f.kind, f.value_type)
    for g in form.groups:
        if boxes := tuple(m.key for m in form.members(g.id)):
            whole[g.key or g.id] = Blank("choice", "", boxes)
    return whole, part


def _same_map(form: Form, result: dict) -> bool:
    """Whether the values were read with the map as it is now."""
    whole, part = _blanks(form)
    read = {
        v["key"] or v["id"]: tuple(o["key"] for o in v.get("options", ())) for v in result["values"]
    }
    # The reader gives a further line on its own if it is really a blank of its own.
    return {k: o for k, o in read.items() if k not in part} == {
        k: blank.options for k, blank in whole.items()
    }


def load_tables(path: Path) -> Tables:
    """The client's columns, as listed by its database (information_schema.columns)."""
    tables: Tables = {}
    try:
        for r in json.loads(path.read_text("utf-8")):
            column = Column(r["data_type"], r["is_nullable"] == "YES", r["column_default"])
            tables.setdefault(r["table_name"], {})[r["column_name"]] = column
    except OSError:
        raise BadMapping([f"{path.name} is missing."]) from None
    except (ValueError, TypeError, KeyError) as e:
        raise BadMapping([f"{path.name} is not a list of columns ({type(e).__name__})."]) from None
    return tables


def add_allowed(path: Path, tables: Tables) -> None:
    """Notes which words the client accepts, where it has given a list. The file may be left out."""
    try:
        lists = tomllib.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        return
    except (OSError, ValueError) as e:
        raise BadMapping([f"{path.name} cannot be read: {e}"]) from None
    problems = []
    for table, columns in lists.items():
        for name, words in columns.items() if isinstance(columns, dict) else [("", None)]:
            where = f"{path.name}, {table}.{name}".rstrip(".")
            if not (isinstance(words, list) and words and all(isinstance(w, str) for w in words)):
                problems.append(f"{where}: needs a list of words")
            elif name not in tables.get(table, {}):
                problems.append(f"{where}: the client has no such column")
            else:
                tables[table][name] = tables[table][name]._replace(allowed=tuple(words))
    if problems:
        raise BadMapping(problems)


def load_mapping(path: Path, form: Form, tables: Tables) -> Mapping:
    try:
        mapping = Mapping.model_validate(tomllib.loads(path.read_text("utf-8")))
    except OSError:
        raise BadMapping([f"{path.name} is missing."]) from None
    except ValidationError as e:
        raise BadMapping(
            [f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()]
        ) from None
    except ValueError as e:
        raise BadMapping([f"{path.name} is not valid TOML: {e}"]) from None
    if problems := _Check(mapping, form, tables).problems:
        raise BadMapping(problems)
    return mapping


class _Check:
    """Compares a mapping with our map of the form and with the client's columns."""

    def __init__(self, mapping: Mapping, form: Form, tables: Tables):
        self.mapping, self.problems = mapping, []
        self.blanks, self.not_whole = _blanks(form)
        self.asked: set[str] = set()

        for n, stop in enumerate(mapping.stop, 1):
            self._when(f"stop {n}", stop.when)
        always: set[str] = set()
        for n, row in enumerate(mapping.row, 1):
            where = f"row {n} ({row.name or row.table})"
            self._when(where, row.when)
            if row.table not in tables:
                self._add(where, f"the client has no table {row.table}")
                continue
            self._row(where, row, tables[row.table], always)
            if not row.when:
                always.add(row.table)
        for name in mapping.ask.keys() - self.asked:
            self._add(f"ask.{name}", "nothing uses this answer")

    def _add(self, where: str, problem: str) -> None:
        self.problems.append(f"{where}: {problem}")

    def _row(self, where: str, row: Row, columns: dict[str, Column], always: set[str]) -> None:
        for name in [*row.columns, *row.link, *row.database_fills]:
            if name not in columns:
                self._add(where, f"the client has no column {row.table}.{name}")
        given = Counter([*row.columns, *row.link, *row.database_fills])
        for name in (n for n, times in given.items() if times > 1):
            self._add(where, f"{name} is given twice")
        for name, table in row.link.items():
            if table not in always:
                self._add(where, f"{name}: no earlier row always makes one for {table}")
        for name in row.database_fills:
            if name in columns and columns[name].default is None:
                self._add(where, f"the database has no default for {name}")
        for name, column in columns.items():
            if name not in given and not column.nullable and column.default is None:
                self._add(where, f"the client requires {name}, and nothing is given for it")
        for name, source in row.columns.items():
            if name in columns:
                self._source(f"{where}, {name}", source, columns[name])

    def _source(self, where: str, source: Source, column: Column) -> None:
        kind = KINDS.get(column.type)
        if kind is None:
            self._add(where, f"columns of type {column.type} are not supported")
            return
        if source.empty and not column.nullable:
            self._add(where, "the client does not accept this one empty")
        if source.ask is not None:
            self._question(where, source.ask)
        for case in source.pick or [source]:
            if isinstance(case, Case):
                self._when(where, case.when)
            if case.field is not None:
                self._fits(where, case.field, kind)
            if case.fixed is not None and _convert(case.fixed, kind) is None:
                self._add(where, f"{case.fixed!r} is not {EXAMPLES.get(kind, 'text')}")
            elif case.fixed is not None and column.allowed and case.fixed not in column.allowed:
                accepted = ", ".join(column.allowed)
                self._add(where, f"the client does not accept {case.fixed!r}, only {accepted}")
        if source.same_as and self._fits(where, source.same_as, "number") and kind != "number":
            self._add(where, "same_as only goes with a number")
        if source.plus_days and self._fits(where, source.plus_days, "number") and kind != "date":
            self._add(where, "plus_days only goes with a date")

    def _blank(self, where: str, key: str) -> Blank | None:
        if key in self.not_whole:
            self._add(where, f"{key} is {self.not_whole[key]}, so use that instead")
        elif key not in self.blanks:
            self._add(where, f"the form has no blank {key}")
        return self.blanks.get(key)

    def _fits(self, where: str, key: str, kind: str) -> bool:
        blank = self._blank(where, key)
        if blank is None:
            return False
        if blank.kind == "text":
            other = {"date": ("number", "whole number"), "number": ("date",)}.get(blank.type, ())
            fits = kind not in ("yes or no", "id", *other)
        else:
            fits = blank.kind == "checkbox" and kind == "yes or no"
        if not fits:
            what = blank.type if blank.kind == "text" else blank.kind
            self._add(where, f"{key} is a {what}, which does not fit a column of kind {kind}")
        return fits

    def _question(self, where: str, name: str) -> Question | None:
        self.asked.add(name)
        if name not in self.mapping.ask:
            self._add(where, f"there is no question ask.{name}")
        return self.mapping.ask.get(name)

    def _when(self, where: str, when: When) -> None:
        for key, wanted in when.items():
            if key.startswith(ASK):
                question = self._question(where, key.removeprefix(ASK))
                allowed = question and list(question.options)
            elif blank := self._blank(where, key):
                allowed = {"choice": list(blank.options), "checkbox": [True, False]}.get(
                    blank.kind, ["filled", "empty"]
                )
            else:
                continue
            if allowed is not None and wanted not in allowed:
                choices = ", ".join(map(str, allowed)) or "compared if it has options"
                self._add(where, f"{key} can only be {choices}")


class Client:
    """One client's folder: columns.json, allowed.toml, and mappings/FORM.toml for each form.

    Read again for every record, so that a mapping can be edited while the app is running.
    """

    def __init__(self, folder: Path, library: Library):
        self.folder, self.library = folder, library

    def forms(self) -> list[str]:
        return sorted(p.stem for p in (self.folder / "mappings").glob("*.toml"))

    def load(self, form: str) -> tuple[Mapping, Tables, Form]:
        if form not in self.library.forms:
            raise BadMapping([f"There is no map of a form called {form}."])
        ours = Form.load(self.library.forms[form][0])
        tables = load_tables(self.folder / COLUMNS)
        add_allowed(self.folder / ALLOWED, tables)
        path = self.folder / "mappings" / f"{form}.toml"
        return load_mapping(path, ours, tables), tables, ours

    def record(self, form: str, result: dict, answers: dict[str, str]) -> dict:
        try:
            mapping, tables, ours = self.load(form)
        except BadMapping as e:
            return _nothing([f"The mapping file needs fixing. {p}" for p in e.problems])
        if not _same_map(ours, result):
            return _nothing(
                ["Our map of this form has changed since it was read. Import the file again."]
            )
        return make_record(form, result, mapping, tables, answers)


def _nothing(errors: list[str]) -> dict:
    return {"text": None, "digest": None, "errors": errors, "warnings": [], "questions": []}


def _convert(value: str | int | bool, kind: str):
    """The value as it goes into the record, or None if it does not fit."""
    if kind == "yes or no" or isinstance(value, bool):
        return value if kind == "yes or no" and isinstance(value, bool) else None
    text = str(value).strip()
    if kind == "text":
        return text or None
    if kind == "date":
        return normalise.date(text)
    if kind == "id":
        try:
            return str(uuid.UUID(text))
        except ValueError:
            return None
    number = normalise.number(text) or normalise.percent(text)
    if number is None:
        return None
    exact = Decimal(number)
    if exact == exact.to_integral_value():
        return int(exact)
    return float(exact) if kind == "number" else None


def _short(text: str, most: int = 90) -> str:
    return text if len(text) <= most else text[: most - 1].rstrip() + "…"


def _shown(value: dict) -> str:
    """What the page says, for a person to read."""
    if value["kind"] == "choice":
        return ", ".join(o["label"] or o["key"] for o in value["options"] if o["marked"])
    return {"checkbox": "Checked", "signature": "Signed"}.get(value["kind"]) or value["raw"]


class _Left(NamedTuple):
    """Why a column got no value, and whether that has been reported already."""

    why: str = ""


class _Maker:
    def __init__(self, result: dict, mapping: Mapping, tables: Tables, answers: dict[str, str]):
        self.values = {v["key"] or v["id"]: v for v in result["values"]}
        self.mapping, self.tables, self.answers = mapping, tables, answers
        # Dictionaries, as the same thing is said once and in order.
        self.errors: dict[str, None] = {}
        self.warnings: dict[str, None] = {}
        self.questions: dict[str, None] = {}
        self.sent: set[str] = set()

    def label(self, key: str) -> str:
        return f"“{_short(self.values[key]['label'] or title(key))}”"

    def _answer(self, name: str) -> str | None:
        self.questions[name] = None
        question, answer = self.mapping.ask[name], self.answers.get(name, "").strip()
        if not answer:
            self.errors[f"“{question.label}” needs an answer."] = None
        elif question.options and answer not in question.options:
            self.errors[f"“{question.label}” has an answer that is not one of the choices."] = None
        else:
            return answer
        return None

    def _unknown(self, key: str) -> str | None:
        """Why a blank cannot be relied on, if it cannot."""
        value = self.values[key]
        if value["status"] == "page_missing":
            page = value.get("form_page")
            where = f"page {page} of the form" if page else "its page"
            return f"{self.label(key)} is not known, as {where} is missing"
        if value["status"] not in ("read", "empty"):
            return f"{self.label(key)} could not be read"
        return None

    def _holds(self, when: When) -> bool | list[str]:
        """Whether every condition is met, or why that cannot be told."""
        unknown, met = [], True
        for key, wanted in when.items():
            if key.startswith(ASK):
                answer = self._answer(key.removeprefix(ASK))
                if answer is None:
                    unknown.append("")  # Reported as a question without an answer.
                else:
                    met &= answer == wanted
            elif why := self._unknown(key):
                unknown.append(why)
            else:
                value = self.values[key]
                if value["kind"] == "choice":
                    met &= wanted in value["raw"]
                elif value["kind"] == "checkbox":
                    met &= value["value"] is wanted
                else:
                    met &= (value["status"] == "read") == (wanted == "filled")
        return unknown if met and unknown else met

    def rows(self) -> list[dict]:
        for stop in self.mapping.stop:
            holds = self._holds(stop.when)
            if holds is True:
                self.errors[stop.reason] = None
            elif holds:
                self.errors |= {
                    f"{why}, so this form cannot be used.": None for why in holds if why
                }
        out = []
        for row in self.mapping.row:
            about = f"{row.name}: " if row.name else ""
            holds = self._holds(row.when)
            if holds is True:
                out.append(self._row(row, about))
            elif holds:
                self.errors |= {f"{about}{why}.": None for why in holds if why}
            else:
                for key in row.when:
                    self._if_unmarked(key)
        return out

    def _if_unmarked(self, key: str) -> None:
        value = {} if key.startswith(ASK) else self.values[key]
        if value.get("kind") == "choice" and value["status"] == "empty":
            said = f"No box is marked for {self.label(key)}, so nothing is added for it."
            self.warnings[said] = None

    def _row(self, row: Row, about: str) -> dict:
        columns, values = self.tables[row.table], {}
        for name, source in row.columns.items():
            column, called = columns[name], f"{about}{title(name)}"
            if source.empty:
                values[name] = None
                continue
            got = self._value(source, KINDS[column.type], called)
            if not isinstance(got, _Left):
                values[name] = got
                if column.allowed and got not in column.allowed:
                    self.errors[
                        f"{called} is “{got}”, but the client only accepts "
                        f"{', '.join(column.allowed)}."
                    ] = None
                if source.guess:
                    self.warnings[f"{called} is a guess: “{got}”. {source.guess}"] = None
            elif column.nullable:
                values[name] = None  # Said openly, so that no default is filled in.
                if got.why:
                    self.warnings[f"{called} is left empty: {got.why}."] = None
            elif got.why:
                self.errors[f"{called} is required, but {got.why}."] = None
        for name, column in columns.items():
            known = name in row.columns or name in row.link or name in row.database_fills
            if column.default is not None and not known:
                self.warnings[
                    f"{about}{title(name)} is not given, so the client's database will fill in "
                    f"its own: {column.default.split('::')[0]}."
                ] = None
        out = {"table": row.table, "values": values}
        return out | {"new_id_of": row.link} if row.link else out

    def _value(self, source: Source, kind: str, called: str):
        if source.ask is not None:
            answer = self._answer(source.ask)
            if answer is None:
                return _Left()
            got = _convert(answer, kind)
            if got is None:
                label = self.mapping.ask[source.ask].label
                self.errors[f"“{label}” must be {EXAMPLES[kind]}."] = None
                return _Left()
            return got
        chosen: Source | Case = source
        if source.pick:
            tried = [(case, self._holds(case.when)) for case in source.pick]
            hits = [case for case, holds in tried if holds is True]
            unknown = [why for _, holds in tried if isinstance(holds, list) for why in holds]
            if unknown:
                return _Left(next(filter(None, unknown), ""))
            if len(hits) > 1:
                self.errors[f"{called} fits more than one place on the form."] = None
                return _Left()
            if not hits:
                return _Left("nothing marked on the form says what it is")
            chosen = hits[0]
        if chosen.fixed is not None:
            return _convert(chosen.fixed, kind)
        got = self._field(chosen.field, kind)
        if source.same_as:
            self._compare(chosen.field, got, source.same_as)
        if source.plus_days and not isinstance(got, _Left):
            days = self._field(source.plus_days, "whole number")
            if isinstance(days, _Left):
                return days
            try:
                return (datetime.date.fromisoformat(got) + datetime.timedelta(days)).isoformat()
            except OverflowError:
                self.errors[f"{self.label(source.plus_days)} is too many days."] = None
                return _Left()
        if not isinstance(got, _Left):
            self.sent.add(chosen.field)
        return got

    def _field(self, key: str, kind: str):
        value = self.values[key]
        if why := self._unknown(key):
            return _Left(why)
        if value["kind"] == "checkbox":
            return value["value"]
        if value["status"] == "empty":
            return _Left(f"{self.label(key)} is empty on the form")
        # What was typed, as the column may ask for a date where our map only says text.
        got = _convert(value["raw"], kind)
        if got is None:
            self.errors[
                f"{self.label(key)} says “{_short(value['raw'])}”, which is not {EXAMPLES[kind]}. "
                "Reopen the form to correct it."
            ] = None
            return _Left()
        return got

    def _compare(self, key: str, figure, words: str) -> None:
        value = self.values[words]
        if value["status"] == "empty":
            return
        said = None if self._unknown(words) else _convert(value["raw"], "number")
        if said is None:
            self.warnings[
                f"{self.label(words)} could not be compared with {self.label(key)}. "
                "Check that they say the same."
            ] = None
        elif said != figure and (not isinstance(figure, _Left) or figure.why):
            self.errors[
                f"{self.label(key)} and {self.label(words)} do not say the same amount."
            ] = None

    def others(self) -> list[dict]:
        """Everything filled in that has no column of its own, or was not sent as it stands."""
        return [
            {
                "key": key,
                "label": v["label"],
                "page": v["form_page"],
                "value": v["value"],
                "text": _shown(v),
            }
            for key, v in self.values.items()
            if v["status"] == "read" and key not in self.sent
        ]


def make_record(
    form: str, result: dict, mapping: Mapping, tables: Tables, answers: dict[str, str]
) -> dict:
    """The record as the exact text to be sent, and everything that is wrong with it.

    It may only be used if there are no errors.
    """
    maker = _Maker(result, mapping, tables, answers)
    if not result.get("approved"):
        maker.errors["This form is not approved yet."] = None
    rows = maker.rows()
    if missing := result["missing_pages"]:
        maker.warnings[
            f"Not in this copy, so not in the record: form page {', '.join(map(str, missing))}."
        ] = None
    if outside := len(result["unmapped"]):
        maker.warnings[
            f"Writing outside the blanks is not in the record ({outside} found). "
            "Check that it does not change what the form says."
        ] = None
    record = {
        "form": form,
        "form_code": result["form"]["code"],
        "approved": result.get("approved"),
        "rows": rows,
        "other_values": maker.others(),
    }
    text = json.dumps(record, indent=2, ensure_ascii=False) + "\n"
    return {
        "text": text,
        "digest": hashlib.sha256(text.encode()).hexdigest(),
        "errors": list(maker.errors),
        "warnings": list(maker.warnings),
        "questions": [
            {
                "name": name,
                "label": mapping.ask[name].label,
                "options": [{"value": v, "label": t} for v, t in mapping.ask[name].options.items()],
            }
            for name in maker.questions
        ],
    }
