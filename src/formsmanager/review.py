"""What a person decided about the values that were read. What was read itself is never changed."""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime

from .normalise import normalise

MOST_TEXT = 5000


class BadReview(ValueError):
    """A decision that does not fit the value. The message is a code for the app."""


def needs_check(value: dict) -> bool:
    if value.get("review") or value["status"] == "page_missing":
        return False  # A missing page is reported once, for the page.
    return bool(value["problems"]) or value["status"] in ("unreadable", "conflict")


def left_to_check(result: dict) -> int:
    return sum(map(needs_check, result["values"])) + sum(
        not u.get("review") for u in result["unmapped"]
    )


def decide(result: dict, id: str, action: str, answer=None) -> dict:
    """The decision to keep about one value of what was read, or about writing outside the blanks."""
    at = datetime.now(UTC).isoformat(timespec="seconds")
    if id in outside(result):
        if action != "approve":
            raise BadReview("only_approve")
        return {"action": "approved", "at": at}
    value = next((v for v in result["values"] if v["id"] == id), None)
    if value is None:
        raise BadReview("unknown_value")
    if action == "correct":
        new = _answer(value, answer)
        if value["status"] not in ("read", "empty") or any(value[k] != new[k] for k in new):
            return {"action": "corrected", "at": at, "answer": answer}
    elif action != "approve":
        raise BadReview("unknown_action")
    elif value["status"] not in ("read", "empty"):
        raise BadReview("needs_an_answer")  # Nothing was read that could be approved.
    return {"action": "approved", "at": at}


def outside(result: dict) -> dict[str, dict]:
    return {f"outside-{n}": u for n, u in enumerate(result["unmapped"])}


def reviewed(result: dict, reviews: dict[str, dict]) -> dict:
    """What was read with every decision applied. A corrected value keeps the reading it replaces."""
    result = deepcopy(result)
    for value in result["values"]:
        value["review"] = review = reviews.get(value["id"])
        if review and review["action"] == "corrected":
            new = _answer(value, review["answer"])
            replaced = [k for k in (*new, "lines") if k in value]
            value["read_as"] = {k: value[k] for k in replaced}
            value.pop("lines", None)
            value |= new
        if review:
            value["review"] = {k: review[k] for k in ("action", "at")}
    for id, item in outside(result).items():
        item |= {"id": id, "review": reviews.get(id)}
    return result


def _answer(value: dict, answer) -> dict:
    """An answer in the same form as something that was read."""
    kind = value["kind"]
    if kind == "text":
        if answer is not None and not isinstance(answer, str):
            raise BadReview("wrong_answer")
        text = " ".join((answer or "").split())
        if len(text) > MOST_TEXT:
            raise BadReview("too_long")
        if not text:
            return {"status": "empty", "raw": None, "value": None}
        expected = value.get("expected_type") or value.get("value_type", "text")
        found, normal = normalise(text, expected)
        return {"status": "read", "raw": text, "value": normal, "value_type": found}
    if kind == "choice":
        keys = [o["key"] for o in value["options"]]
        one = value["choose"] == "one"
        marked = ([] if answer is None else [answer]) if one else answer
        if not isinstance(marked, list) or any(k not in keys for k in marked):
            raise BadReview("wrong_answer")
        marked = [k for k in keys if k in marked]
        return {
            "status": "read" if marked else "empty",
            "raw": marked,
            "value": (marked[0] if marked else None) if one else marked,
            "options": [o | {"marked": o["key"] in marked} for o in value["options"]],
        }
    yes, no = (True, False) if kind == "checkbox" else ("present", "absent")
    if type(answer) is not type(yes) or answer not in (yes, no):
        raise BadReview("wrong_answer")
    return {"status": "read" if answer == yes else "empty", "value": answer}


def suggestions(value: dict) -> list[str]:
    """Whole answers that the reader also considered."""
    if value["kind"] != "text":
        return []
    raw, others = value["raw"] or "", value.get("other_readings") or []
    if isinstance(others, dict):  # By line. With one doubtful line, the rest is known.
        if len(others) != 1:
            others = []
        else:
            [(key, texts)] = others.items()
            lines = value.get("lines") or []
            others = [
                " ".join(filter(None, (t if x["key"] == key else x["raw"] for x in lines)))
                for t in texts
            ]
    found = [c["raw"] for c in value.get("candidates", []) if c["raw"]] + others
    # Other readings may be of one part of a line only. Those are no use as an answer.
    whole = [t for t in found if len(t) >= 0.75 * len(raw)]
    return [t for t in dict.fromkeys(whole) if t != raw][:4]
