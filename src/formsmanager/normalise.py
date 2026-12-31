"""Turn dates, amounts and phone numbers, as typed, into one standard form each.

Nothing here corrects a value. Text that does not clearly fit its type gives no value and a problem.
"""

from __future__ import annotations

import datetime
import re

MONTHS = [
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
]
ONES = [
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
]
TENS = ["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
NUMBER = re.compile(r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")


def _iso(year: str, month: int, day: str) -> str | None:
    full = int(year) + (2000 if len(year) == 2 else 0)
    try:
        return datetime.date(full, month, int(day)).isoformat()
    except ValueError:
        return None


def date(text: str) -> str | None:
    """Month first, as in the United States."""
    text = " ".join(text.split())
    if m := re.fullmatch(r"(\d{1,2})([/.-])(\d{1,2})\2(\d{4}|\d{2})", text):
        return _iso(m[4], int(m[1]), m[3])
    if m := re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", text):
        return _iso(m[1], int(m[2]), m[3])
    if m := re.fullmatch(r"([A-Za-z]+)\.? (\d{1,2})(?:st|nd|rd|th)?,? ?(\d{4})", text):
        name = m[1].lower()
        found = [i for i, month in enumerate(MONTHS, 1) if name in (month, month[:3], month[:4])]
        return _iso(m[3], found[0], m[2]) if found else None
    return None


def words_to_number(text: str) -> str | None:
    """'Two Hundred Ten Thousand and 50/100' to '210000.50'."""
    text = re.sub(r"\bdollars?\b", " ", text.lower())
    cents = 0
    if m := re.search(r"\s*(?:and|&)?\s*(\d{1,2}|no|xx)\s*/\s*(?:100|xx)\s*$", text):
        cents, text = int(m[1]) if m[1].isdigit() else 0, text[: m.start()]
    total = part = 0
    last = None
    words = re.split(r"[\s-]+", text.replace(",", " ").strip())
    for i, word in enumerate(words):
        if word in ONES:
            n = ONES.index(word)
            if last == "one" or (last == "ten" and not 0 < n < 10):
                return None
            part, last = part + n, "one"
        elif word in TENS:
            if last in ("one", "ten"):
                return None
            part, last = part + 10 * (TENS.index(word) + 2), "ten"
        elif word == "hundred" and 0 < part < 100:
            part, last = part * 100, "hundred"
        elif word in ("thousand", "million") and part:
            scale = 1000 if word == "thousand" else 1_000_000
            if total and total % (scale * 1000):
                return None
            total, part, last = total + part * scale, 0, "scale"
        elif word != "and" or i in (0, len(words) - 1):
            return None
    return f"{total + part}.{cents:02}" if last else None


def money(text: str) -> str | None:
    bare = re.sub(r"^\$\s*", "", text.strip())
    if NUMBER.fullmatch(bare):
        whole, _, cents = bare.replace(",", "").partition(".")
        # Three decimals is more likely a comma misread as a point, so it is not accepted.
        return f"{int(whole)}.{cents or '00'}" if len(cents) in (0, 2) else None
    return words_to_number(text)


def percent(text: str) -> str | None:
    bare = re.sub(r"\s*%$", "", text.strip())
    return bare if re.fullmatch(r"\d{1,3}(?:\.\d+)?", bare) and float(bare) <= 100 else None


def number(text: str) -> str | None:
    text = text.strip()
    if NUMBER.fullmatch(text):
        return text.replace(",", "")
    return money(text)


def phone(text: str) -> str | None:
    if not re.fullmatch(r"(?:\+?1[\s.-]*)?\(?\d{3}\)?[\s./-]*\d{3}[\s.-]*\d{4}", text.strip()):
        return None
    return "+1" + re.sub(r"\D", "", text)[-10:]


def email(text: str) -> str | None:
    text = text.strip()
    return text.lower() if re.fullmatch(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", text) else None


KINDS = {
    "date": date,
    "money": money,
    "percent": percent,
    "number": number,
    "phone": phone,
    "email": email,
}


def normalise(text: str, kind: str) -> tuple[str, str | None]:
    """The kind of value found, and the value, or None if the text does not fit the kind."""
    if kind in KINDS:
        return kind, KINDS[kind](text)
    # The map may call a date or an amount plain text. Only an unmistakable one is converted.
    if (found := date(text)) and not re.fullmatch(r"\d{1,2}([.-])\d{1,2}\1\d{2}", text.strip()):
        return "date", found
    if re.fullmatch(r"\$\s*[\d,]+(?:\.\d\d)?|\d{1,3}(?:,\d{3})+(?:\.\d\d)?", text.strip()):
        return "money", money(text)
    return "text", " ".join(text.split())
