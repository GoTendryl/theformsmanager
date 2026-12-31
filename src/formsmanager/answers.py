"""Questions for a client, and checks on the answers that come back.

Error messages name the field but never repeat the answer, which may be private.
"""

from __future__ import annotations

import json
from pathlib import Path

from .schema import Form, FormField

Answers = dict[str, str | bool | int | float | list[str] | None]


class AnswerError(ValueError):
    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("\n".join(problems))


def questions(form: Form) -> list[dict]:
    """One entry per thing to ask, in form order. Signatures are left for signing by hand."""
    out, seen = [], set()
    groups = {g.id: g for g in form.groups}
    for f in form.fields:
        if f.kind == "signature":
            continue
        if f.group_id:
            if f.group_id in seen:
                continue
            seen.add(f.group_id)
            g, members = groups[f.group_id], form.members(f.group_id)
            out.append(
                {
                    "id": g.id,
                    "key": g.key,
                    "label": g.label,
                    "type": "choose_one" if g.exclusive else "choose_any",
                    "page": f.page + 1,
                    "required": any(m.required for m in members),
                    "options": [{"id": m.id, "key": m.key, "label": m.label} for m in members],
                    "label_confidence": g.label_confidence,
                }
            )
        else:
            out.append(
                {
                    "id": f.id,
                    "key": f.key,
                    "label": f.label,
                    "type": "yes_no" if f.kind == "checkbox" else f.value_type,
                    "page": f.page + 1,
                    "required": f.required,
                    "options": [{"id": o, "label": o} for o in f.options],
                    "label_confidence": f.label_confidence,
                }
            )
    return out


def load_answers(path: str | Path) -> Answers:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise AnswerError(["The answers file must be a JSON object of id to value."])
    return data


def resolve(form: Form, answers: Answers) -> list[tuple[FormField, str | bool]]:
    """Turn answers into a value per field, or raise listing every problem at once.

    Answers may be given by id or by key. Ids win if a form has a key that looks like one.
    """
    fields = {f.id: f for f in form.fields}
    groups = {g.id: g for g in form.groups}
    values: dict[str, str | bool] = {}
    problems = []
    by_key = {x.key: x.id for x in [*form.fields, *form.groups] if x.key}
    asked: dict[str, str] = {}

    for name, value in answers.items():
        if value is None or value == "" or value == []:
            continue
        key = name if name in fields or name in groups else by_key.get(name, name)
        if key in asked:
            problems.append(f"{name}: the same blank is also answered as {asked[key]}")
            continue
        asked[key] = name
        if key in groups:
            members = form.members(key)
            for choice in value if isinstance(value, list) else [value]:
                match = [m for m in members if choice in (m.id, m.key)] or [
                    m for m in members if m.label.casefold() == str(choice).casefold()
                ]
                if len(match) == 1:
                    values[match[0].id] = True
                else:
                    problems.append(f"{key}: a choice does not match exactly one option")
        elif key not in fields:
            problems.append(f"{key}: no such field in this form")
        elif fields[key].kind == "signature":
            problems.append(f"{key}: signatures must be signed by hand")
        elif fields[key].kind == "checkbox":
            if isinstance(value, bool):
                values[key] = values.get(key, False) or value
            else:
                problems.append(f"{key}: a checkbox needs true or false")
        elif isinstance(value, (bool, list, dict)):
            problems.append(f"{key}: needs text")
        elif fields[key].options and str(value) not in fields[key].options:
            problems.append(f"{key}: not one of the listed options")
        else:
            values[key] = str(value)

    for g in form.groups:
        if g.exclusive and sum(values.get(m.id) is True for m in form.members(g.id)) > 1:
            problems.append(f"{g.id}: only one option may be chosen")
    if problems:
        raise AnswerError(problems)
    return [(fields[i], v) for i, v in values.items()]


def missing_required(form: Form, answers: Answers) -> list[str]:
    given = {f.id for f, v in resolve(form, answers) if v is not False}
    missing = []
    for q in questions(form):
        ids = {o["id"] for o in q["options"]} if q["type"].startswith("choose") else {q["id"]}
        if q["required"] and not ids & given:
            missing.append(q["id"])
    return missing
