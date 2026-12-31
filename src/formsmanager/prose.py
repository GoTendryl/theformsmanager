"""Label blanks that sit inside running text, as in contracts and disclosure statements.

The page is read as rows of words and blanks. A blank is explained by the caption printed under it,
otherwise by the sentence it interrupts. A blank line with nothing of its own continues the last one.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from itertools import pairwise

from .label import label_page, tidy, value_type
from .marks import CAPTION, captions_below
from .pdf import Word
from .schema import BBox, FormField, Group

BLANK = "___"
BOXES = frozenset("_\u25a1\u2610\u25cb")  # Blanks and boxes that came through as text.
LONGEST = 120
LINE_NUMBER = re.compile(r"^\d{1,3}\.$")
MARKER = re.compile(r"^\(?(?:\d{1,2}|[a-zA-Z]|[ivx]{1,4}|[IVX]{1,4})[.)]$")
BRACKET = re.compile(r"-{3,}\W*(.*?)\W*-{3,}")
ONE = re.compile(r"\b(?:check|choose|select|mark) (?:only )?one\b", re.IGNORECASE)
ANY = re.compile(r"\b(?:check|choose|select|mark) (?:all|any)\b", re.IGNORECASE)
INSTRUCTION = re.compile(
    r"\(?\b(?:check|choose|select|mark) (?:only )?(?:one|all|any)[^.)]*[.)]*", re.IGNORECASE
)
GENERIC = re.compile(r"^(?:x|by|its|accepted by|and|or)?[:\s]*$", re.IGNORECASE)
WEAK = re.compile(
    r"^(?:\W|\b(?:or|and|to|of|at|by|from|through|dollars|percent|day|the)\b)*$", re.IGNORECASE
)
PARTIES = (
    "seller", "buyer", "owner", "tenant", "landlord", "lessor", "lessee", "client", "licensee",
    "broker", "agent", "facilitator", "builder",
)  # fmt: skip
_ANY_PARTY = "|".join(PARTIES)
PARTY = re.compile(
    rf"\b((?:{_ANY_PARTY})['\u2019]s (?:agent|broker)|(?:{_ANY_PARTY}))(?!\w*[a-z])", re.IGNORECASE
)
SIGNER = re.compile(
    rf"^\(?(?:real estate |listing |selling )?(?:{'|'.join(PARTIES)})(?:\(s\)|s)?"
    r"(?:['\u2019]s (?:agent|broker))?\d?\)?$",
    re.IGNORECASE,
)


@dataclass
class Item:
    text: str  # Empty for a blank.
    box: BBox
    field: FormField | None = None


@dataclass
class Row:
    y: float
    items: list[Item] = field(default_factory=list)

    @property
    def text(self) -> str:
        return _text(self.items)


def _text(items: list[Item]) -> str:
    parts = []
    for i in items:
        if i.field is None:
            parts.append(i.text)
        elif i.field.kind != "checkbox":
            parts.append(BLANK)
    return " ".join(parts)


def _rejoin(items: list[Item]) -> list[Item]:
    """Undo letter spacing: "B u y e r" is one word."""
    out: list[Item] = []
    run: list[Item] = []

    def flush():
        if len(run) >= 5 and sum(len(i.text) == 1 for i in run) >= 0.6 * len(run):
            gaps = sorted(b.box[0] - a.box[2] for a, b in pairwise(run))
            usual = gaps[len(gaps) // 3]
            word = [run[0]]
            for a, b in pairwise(run):
                if b.box[0] - a.box[2] > usual + 2.2:
                    out.append(_merge(word))
                    word = []
                word.append(b)
            out.append(_merge(word))
        else:
            out.extend(run)
        run.clear()

    for i in items:
        if i.field is None and len(i.text) <= 3 and not LINE_NUMBER.match(i.text):
            if run and i.box[0] - run[-1].box[2] > 14:
                flush()
            run.append(i)
        else:
            flush()
            out.append(i)
    flush()
    return out


def _merge(items: list[Item]) -> Item:
    boxes = [i.box for i in items]
    return Item(
        "".join(i.text for i in items),
        (boxes[0][0], min(b[1] for b in boxes), boxes[-1][2], max(b[3] for b in boxes)),
    )


class Page:
    def __init__(self, fields: list[FormField], words: list[Word], size: tuple[float, float]):
        def points(b: BBox) -> BBox:
            return b[0] * size[0], b[1] * size[1], b[2] * size[0], b[3] * size[1]

        self.fields = fields
        self.choice: dict[str, str] = {}  # Checkbox id to the question it answers.
        self.box = {f.id: points(f.bbox) for f in fields}
        self.words = [(w.text, points(w.bbox)) for w in words if set(w.text) - BOXES]
        boxes = [self.box[f.id] for f in fields if f.kind == "checkbox"]
        self.words = [
            (t, b)
            for t, b in self.words
            if any(c.isalnum() for c in t)
            or not any(
                o[0] - 1 < (b[0] + b[2]) / 2 < o[2] + 1 and o[1] - 2 < (b[1] + b[3]) / 2 < o[3] + 2
                for o in boxes
            )
        ]  # A box typed as a symbol, such as "!" in a symbol font, is not a word.
        self.rows: list[Row] = []
        for text, box in sorted(self.words, key=lambda w: w[1][3]):
            row = next((r for r in self.rows[-3:] if abs(r.y - box[3]) < 2.5), None)
            if row is None:
                row = Row(box[3])
                self.rows.append(row)
            row.items.append(Item(text, box))
        for row in self.rows:
            row.items.sort(key=lambda i: i.box[0])
            row.items = _rejoin(row.items)
        for f in fields:
            box = self.box[f.id]
            y = box[3]
            near = min(self.rows, key=lambda r: abs(r.y - y), default=None)
            if near is None or abs(near.y - y) > 7:
                near = Row(y)
                self.rows.append(near)
            near.items.append(Item("", box, f))
        self.rows.sort(key=lambda r: r.y)
        self._drop_line_numbers()
        self.brackets: list[tuple[int, float, float, str]] = []
        self._pull_brackets()
        for row in self.rows:
            row.items.sort(key=lambda i: i.box[0])
        self.at = {
            i.field.id: (n, k)
            for n, row in enumerate(self.rows)
            for k, i in enumerate(row.items)
            if i.field
        }

    def _drop_line_numbers(self) -> None:
        """Numbers down the margin (1. 2. 3. ...) are not item numbers and explain nothing."""
        firsts = []
        for row in self.rows:
            first = min(row.items, key=lambda i: i.box[0])
            if LINE_NUMBER.match(first.text):
                firsts.append((int(first.text[:-1]), row, first))
        length: list[int] = []
        before: list[int | None] = []
        for j, (value, _, _) in enumerate(firsts):
            options = [i for i in range(j) if 0 < value - firsts[i][0] <= 2]
            best = max(options, key=lambda i: length[i], default=None)
            length.append(1 + (length[best] if best is not None else 0))
            before.append(best)
        if not length or max(length) < 5:
            return
        j: int | None = length.index(max(length))
        while j is not None:
            _, row, item = firsts[j]
            row.items.remove(item)
            j = before[j]
        self.rows = [r for r in self.rows if r.items]

    def _pull_brackets(self) -> None:
        """Rows like "------(Check one.)------" span the choices printed just above them."""
        keep: list[Row] = []
        for row in self.rows:
            words = [i for i in row.items if i.field is None]
            text = _text(words)
            if "---" in text and BRACKET.search(text):
                parts: list[list[Item]] = []
                for i in words:
                    if parts and i.box[0] - parts[-1][-1].box[2] < 15:
                        parts[-1].append(i)
                    else:
                        parts.append([i])
                for part in parts:
                    if m := BRACKET.search(_text(part)):
                        self.brackets.append((len(keep) - 1, part[0].box[0], part[-1].box[2], m[1]))
                row.items = [i for i in row.items if i.field]
                if not row.items:
                    continue
            keep.append(row)
        self.rows = keep

    def note(self, f: FormField) -> str:
        """What a bracket under this blank says, as in "-----(Earnest Money Holder)-----"."""
        x0, _, x1, _ = self.box[f.id]
        for n, a, b, text in self.brackets:
            here = n == self.at[f.id][0] and a - 5 < x1 and x0 < b + 5
            if here and not ONE.search(text) and not ANY.search(text):
                return text.strip('()\u201c\u201d"')
        return ""

    # Reading outwards from a blank

    def left(self, n: int, k: int) -> list[Item]:
        """Words before a blank, back to the previous blank or the start of the row."""
        out: list[Item] = []
        for i in reversed(self.rows[n].items[:k]):
            if i.field or out and out[0].box[0] - i.box[2] > 40:
                break
            out.insert(0, i)
        return out

    def right(self, n: int, k: int) -> list[Item]:
        out: list[Item] = []
        edge = self.rows[n].items[k].box[2]
        for i in self.rows[n].items[k + 1 :]:
            if i.field or i.box[0] - (out[-1].box[2] if out else edge) > 40:
                break
            out.append(i)
        return out

    def above(self, n: int, x0: float, x1: float) -> int | None:
        for m in range(n - 1, -1, -1):
            row = self.rows[m]
            if self.rows[n].y - row.y > 40:
                return None
            if any(i.box[2] > x0 - 5 and i.box[0] < x1 for i in row.items):
                return m
        return None

    def _run(self, m: int, x0: float, x1: float) -> list[Item]:
        """The unbroken stretch of a row that reaches into this span, after its last blank."""
        out: list[Item] = []
        for i in self.rows[m].items:
            if out and i.box[0] - out[-1].box[2] > 40:
                if out[-1].box[2] > x0:
                    break
                out = []
            out.append(i)
        return out if out and out[-1].box[2] > x0 and out[0].box[0] < x1 else []

    def lead_in(self, n: int, start: str, x0: float, x1: float, limit: int = 3) -> str:
        """Extend text upwards to where its sentence begins."""
        text, current = start, n
        for _ in range(limit):
            if _begins(text):
                break
            m = self.above(current, x0, x1)
            if m is None or self.rows[current].y - self.rows[m].y > 34:
                break
            row = self._run(m, x0 - 40, x1 + 5)
            upper = _text(row)
            words = [i for i in row if not MARKER.match(i.text)]
            if "\u00a9" in upper:
                break
            if text and not (words and words[0].box[0] < x0 + 8):
                break
            if text[:1].isupper() and (upper.isupper() or abs(words[0].box[0] - x0) > 12):
                break  # A centred title, not the start of this sentence.
            whole = text.startswith("(") and text.rstrip(" .:").endswith(")")
            ended = re.search(r"[.:;?!][\u201d\")]*$", upper)
            if not text and re.fullmatch(CAPTION, upper.strip()):
                current = m
                continue
            if not row or row[-1].field or CAPTION.fullmatch(upper.strip()):
                break
            blanks = [j for j, i in enumerate(row) if i.field]
            if blanks:
                upper = _text(row[blanks[-1] + 1 :]).lstrip(" ,.")
                return _last_sentence(f"{upper} {text}".strip())
            if text and ended and not whole:
                break
            if text and not ended and not whole and len(words) <= 3 and row[-1].box[2] < x0 + 120:
                break  # A caption or heading; a wrapped sentence would fill its row.
            text = f"{upper} {text}".strip()
            current = m
            if ended and not whole and not start:
                # Nothing on the row itself: the sentence just above is the question.
                start = text
                if len(_last_sentence(text)) > 40:
                    break
        return _last_sentence(text)


def _begins(text: str) -> bool:
    first = text.split(" ", 1)[0]
    return bool(MARKER.match(first)) or bool(re.match(r"^(?:Option \d|[A-Z]{3,}[A-Z ,/']*:)", text))


def _last_sentence(text: str) -> str:
    text = text.strip()
    cut = 0
    for m in re.finditer(
        r"(?<![.(]\w)(?<!\be\.g)(?<!\bi\.e)[.;?!][\u201d\")]*\s+(?=[\"(\u201c]?[A-Z])", text
    ):
        rest = text[m.end() :]
        if len(re.findall(r"\w{2,}", rest)) >= 2 and not re.match(r"\((?:If|e\.g|i\.e)", rest):
            cut = m.end()
    return text[cut:]


def _first_sentence(text: str, limit: int = 110) -> str:
    m = re.search(
        r"(?<!\be\.g)(?<!\bi\.e)(?<=\w\w)[.;?!][\u201d\")]*(?=\s+[\"(\u201c]?[A-Z]|$)", text
    )
    text = text[: m.end()] if m else text
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0]


def _strip_marker(text: str) -> tuple[str, str]:
    marker = ""
    while text and MARKER.match(text.split(" ", 1)[0]):
        first, _, text = text.partition(" ")
        marker = f"{marker} {first}".strip()
    return marker, text


def _clean(text: str) -> str:
    text = re.sub(r"^[\s,.;)\u201d%]+(?=\s*[A-Za-z(])", "", text)
    text = re.sub(r"[\s($,]+$", "", text)
    if len(text) > LONGEST:  # The words nearest the blank say the most.
        text = "\u2026" + text[-LONGEST:].split(" ", 1)[-1]
    return tidy(text)


def label_prose(
    fields: list[FormField], words: list[Word], size: tuple[float, float]
) -> tuple[list[FormField], list[Group]]:
    page = Page(fields, words, size)
    order = sorted(fields, key=lambda f: page.at[f.id])
    captions = _captions(page, [f for f in order if f.kind != "checkbox"])
    groups = _group(page, [f for f in order if f.kind == "checkbox"])
    asked = {g.id: g.label for g in groups}
    for f in order:
        if f.kind == "checkbox" and not f.label:
            f.label_confidence = 0.0
    page.choice = {f.id: asked[f.group_id] for f in order if f.group_id}
    for f in order:
        if f.kind != "checkbox":
            _label_text(page, f, captions)
    _borrow(page, [f for f in order if not f.label], words, size)
    _name_signers(page, order, captions)
    return order, groups


def _borrow(page: Page, bare: list[FormField], words: list[Word], size) -> None:
    """Whatever still has no label takes the nearest text, as on forms that are not prose."""
    if not bare:
        return
    guesses, _ = label_page(
        [f.model_copy(update={"group_id": None}) for f in page.fields], words, size
    )
    by_id = {g.id: g for g in guesses}
    for f in bare:
        guess = by_id.get(f.id)
        if guess and guess.label:
            f.label, f.label_confidence = guess.label, min(0.6, guess.label_confidence)


# Text blanks


def _captions(page: Page, fields: list[FormField]) -> dict[str, str]:
    """The caption under each blank, when it has one."""
    out: dict[str, str] = {}
    for f in fields:
        box = page.box[f.id]
        if note := page.note(f):
            out[f.id] = note
            continue
        # Blanks that share one rule are captioned together: Address      City      Zip
        line = [b for g in fields if abs((b := page.box[g.id])[3] - box[3]) < 1]
        x0, x1 = box[0], box[2]
        for b in sorted(line):
            if 0 <= b[0] - x1 < 8:
                x1 = b[2]
        for b in sorted(line, reverse=True):
            if 0 <= x0 - b[2] < 8:
                x0 = b[0]
        below = captions_below((x0, box[3], x1), page.words)
        found = [c for c in below if not ONE.search(c[0]) and not ANY.search(c[0])]
        if found:
            mine = min(found, key=lambda c: abs(c[1] - box[0]))
            out[f.id] = mine[0][1:-1].strip(' \u201c\u201d"')
    return out


def _label_text(page: Page, f: FormField, captions: dict[str, str]) -> None:
    n, k = page.at[f.id]
    before, after = page.left(n, k), page.right(n, k)
    marker, lead = _strip_marker(_text(before))
    caption = captions.get(f.id)
    trail = _text(after)
    f.kind = "text"
    confidence = 0.95
    money = lead.rstrip().endswith("$")
    lead_bare = re.sub(r"[\s$(]+$", "", lead)

    if caption:
        generic = GENERIC.match(lead_bare)
        label = caption if generic else f"{_last_sentence(lead_bare)} ({caption})"
    elif re.search(r"\w", lead_bare):
        if page.rows[n].items[:k] and before and before[0] is page.rows[n].items[0]:
            x0 = before[0].box[0]
            lead = page.lead_in(n, _text(before), x0, x0 + 200)
            lead = re.sub(r"[\s$(]+$", "", _strip_marker(lead)[1])
        else:
            lead = _last_sentence(lead_bare)
        label = _clean(lead)
        earlier = [
            i.field for i in page.rows[n].items[:k] if i.field and i.field.kind != "checkbox"
        ]
        if WEAK.match(label) and earlier:  # "______ Dollars ($______)", "Page ____ of ____"
            label = f"{earlier[-1].label.split(BLANK)[0].strip()} {BLANK} {label}"
        elif re.fullmatch(r"\W*(?:19|20)", lead_bare) and earlier:  # "dated ______, 20__"
            label = f"{earlier[-1].label.split(BLANK)[0].strip()} (year)"
        words = re.findall(r"\w+", trail)
        if (
            not re.search(r"[:?]\s*$", lead)
            and words
            and re.match(r"^[%a-z]|^[A-Z]\w+ Days\b", trail)
            and not re.match(r"^(?:or|and)\b", trail)
        ):
            label = f"{label} {BLANK} {_first_sentence(trail)}"
    else:
        beside = page.rows[n].items[k - len(before) - 1].field if k > len(before) else None
        written = beside is not None and beside.kind != "checkbox" and not money
        if written and page.box[f.id][0] - page.box[beside.id][2] > 30:
            beside = None  # The other column.
        if beside is not None:
            # Only a "$" or nothing stands between this blank and the one before it.
            label = beside.label.split(BLANK)[0].strip() if beside.kind != "checkbox" else ""
            question = page.choice.get(beside.id, "")
            if beside.kind == "checkbox":
                label = " \u2013 ".join(t for t in (question, beside.label) if t)
            if money and "$" not in label:
                label += " ($)"
            f.label, f.label_confidence = tidy(label), 0.8
            f.value_type = "number" if money or trail.startswith(("%", "percent")) else "text"
            return
        previous = _continued(page, f, n, k) if not marker else None
        full = re.search(r"\w{3,}", trail) and not re.match(r"^\W*\(\u201c", trail)
        if previous and not captions.get(previous.id):
            f.continues = previous.continues or previous.id
            head = next(g for g in page.fields if g.id == f.continues)
            line = 2 + sum(g.continues == head.id for g in page.fields if g is not f)
            label = f"{head.label} (line {line})"
            f.label, f.label_confidence, f.value_type = label, 0.9, "text"
            return
        box = page.box[f.id]
        own_row = not any(i.field and box[0] - i.box[2] < 30 for i in page.rows[n].items[:k])
        upper = page.lead_in(n, "", box[0], box[2]) if own_row and not marker else ""
        upper = _strip_marker(upper)[1]
        if re.search(r"\w", upper) and not (full and re.search(r"[.;]$", upper)):
            label = _clean(upper)
            if full:
                label = f"{label} {BLANK} {_first_sentence(trail)}"
        elif full:
            label = f"{BLANK} {_first_sentence(trail)}"
            confidence = 0.85
        else:
            label, confidence = _clean(upper), 0.4
    f.label = tidy(label)
    f.label_confidence = confidence if re.search(r"\w", f.label) else 0.0
    if re.search(r"\bsign(?:ature| here)\b", caption or f.label[:60], re.IGNORECASE) or (
        caption and SIGNER.match(caption) and _shares_rule_with_date(page, f, captions)
    ):
        f.kind = "signature"
        return
    f.value_type = value_type(caption or f.label.split(BLANK)[0][-70:])
    if f.value_type == "text" and (
        money or re.match(r"^%|^percent|^(?:calendar |business )?days\b", trail, re.IGNORECASE)
    ):
        f.value_type = "number"


def _continued(page: Page, f: FormField, n: int, k: int) -> FormField | None:
    """The blank that this empty line carries on from: the last thing on the row above."""
    box = page.box[f.id]
    if any(i.field and box[0] - i.box[2] < 30 for i in page.rows[n].items[:k]):
        return None
    m = page.above(n, box[0], box[2])
    if m is None or page.rows[n].y - page.rows[m].y > 34:
        return None
    row = [i for i in page.rows[m].items if i.box[2] > box[0] and i.box[0] < box[2]]
    while row and row[-1].field is None and not re.search(r"\w", row[-1].text):
        row.pop()
    last = row[-1].field if row else None
    if last is None or last.kind == "checkbox" or page.box[last.id][2] < box[2] - 60:
        return None
    return last


def _shares_rule_with_date(page: Page, f: FormField, captions: dict[str, str]) -> bool:
    box = page.box[f.id]
    return any(
        captions.get(g.id, "").lower() == "date"
        and abs(page.box[g.id][3] - box[3]) < 1
        and 0 <= page.box[g.id][0] - box[2] < 8
        for g in page.fields
    )


def _name_signers(page: Page, order: list[FormField], captions: dict[str, str]) -> None:
    """Say whose name, date or phone each line of a signature block wants."""
    columns: dict[int, list[FormField]] = defaultdict(list)
    middle = 0.5 * max((b[2] for b in page.box.values()), default=0)
    for f in order:
        if f.id in captions or f.label.lower() == "client":
            columns[int(page.box[f.id][0] > middle * 0.98)].append(f)
    signers: list[tuple[str, float, list[FormField]]] = []
    for column, members in columns.items():
        party, current, seen, last = "", [], set(), None
        for f in members:
            caption = captions.get(f.id, f.label)
            box = page.box[f.id]
            own = PARTY.search(caption)
            heading = _heading(page, last, f)
            paired = SIGNER.match(caption) or (
                caption.lower() == "date" and _shares_previous_rule(page, last, f)
            )
            kind = re.sub(r"\W+", " ", caption.lower())
            restart = heading or (SIGNER.match(caption) and True) or kind in seen
            if restart or not current:
                current, seen = [], set()
                party = heading or (own[1] if own else party)
                signers.append((party, box[3] + column * 0.5, current))
            elif own and not heading and not paired and party.lower() not in PARTIES:
                party = own[1]
                signers[-1] = (party, signers[-1][1], current)
            current.append(f)
            seen.add(kind)
            last = f
    totals: dict[str, int] = defaultdict(int)
    signers = [(p.title().replace("\u2019S", "\u2019s"), y, m) for p, y, m in signers if p]
    for party, _, _ in signers:
        totals[party] += 1
    count: dict[str, int] = defaultdict(int)
    for party, _, members in sorted(signers, key=lambda s: s[1]):
        count[party] += 1
        name = f"{party} {count[party]}" if totals[party] > 1 else party
        for f in members:
            f.context = name
            f.label = f"{f.label} ({name})"


def _shares_previous_rule(page: Page, last: FormField | None, f: FormField) -> bool:
    return last is not None and abs(page.box[last.id][3] - page.box[f.id][3]) < 1


def _heading(page: Page, last: FormField | None, f: FormField) -> str:
    """A heading such as "SELLER" standing over this column, below the previous blank."""
    box = page.box[f.id]
    top = page.box[last.id][3] if last else box[3] - 60
    for row in reversed(page.rows):
        if not top < row.y < box[3] - 4:
            continue
        words = [i for i in row.items if not i.field and box[0] - 90 < i.box[0] < box[2]]
        text = _text(words).strip(" :")
        if (
            words
            and text.isupper()
            and len(words) <= 3
            and PARTY.search(text.replace("\u2019S", ""))
            and not any(i.field for i in row.items if i.box[0] < box[2] and i.box[2] > box[0])
        ):
            return text
    return ""


# Checkboxes


def _option(page: Page, f: FormField, short: bool) -> str:
    """The words after a checkbox, up to the next one."""
    n, k = page.at[f.id]
    items: list[Item] = []
    row = page.rows[n].items
    before = _text(page.left(n, k))
    if k + 1 < len(row) and row[k + 1].field and re.search(r"[a-z]", before) and not short:
        # "or, if checked, to [ ] ______": the words in front belong to the box and its blank.
        return _clean(f"{_last_sentence(before)} {BLANK}")
    ended = True
    for i in row[k + 1 :]:
        if i.field and i.field.kind == "checkbox":
            ended = False
            break
        items.append(i)
    text = _text(items)
    if short:
        text = _short(text)
    elif ended:
        for m in range(n + 1, min(n + 4, len(page.rows))):
            if re.search(r"[.:;?!]$", text) or text.endswith(BLANK) or not items:
                break
            below = page.rows[m]
            if below.y - page.rows[m - 1].y > 16 or any(i.field for i in below.items):
                break
            if abs(below.items[0].box[0] - items[0].box[0]) > 30:
                break
            text += " " + below.text
        marker, text = _strip_marker(text)
        text = f"{marker} {_first_sentence(text, 180)}".strip()
    if not short and not ended and MARKER.fullmatch(text):
        rest = " ".join(i.text for i in row[k + 1 :] if not i.field)
        marker, rest = _strip_marker(rest)
        text = f"{marker} {_first_sentence(rest, 180)}"
    if re.fullmatch(rf"\W*{BLANK}\W*", text):
        text = "Amount ($)" if "$" in text else "Other"
    text = re.sub(rf"[:\s]*{BLANK}[\s.,]*$", "", text)
    return tidy(re.sub(r"\s+(?:or|and)$", "", INSTRUCTION.sub("", text)))


def _short(text: str) -> str:
    """Choices inside a sentence are set in capitals: "IS NOT a foreign person"."""
    m = re.match(
        r"^((?:[A-Z][A-Z\u2019'/\-]+|\([A-Z]+\))(?:\s+[A-Z][A-Z\u2019'/\-]*)*)[:,.]?(?=\s|$)", text
    )
    if m and not m[1].startswith("IF"):
        return m[1]
    m = re.match(
        r"^((?:[A-Z][\w\u2019'/\-]*|&|of|for|and|or|to|in)(?:\s+(?=[A-Z&]|of |for |to |in ))?)+",
        text,
    )
    return m[0].strip() if m and len(m[0]) > 2 else _first_sentence(text)


def _group(page: Page, boxes: list[FormField]) -> list[Group]:
    groups: list[Group] = []
    done: set[str] = set()

    def add(members: list[FormField], label: str, exclusive: bool, confidence: float) -> None:
        group = Group(
            id=f"{members[0].id}_group",
            label=tidy(INSTRUCTION.sub("", label)),
            exclusive=exclusive,
            label_confidence=confidence if label.strip() else 0.0,
        )
        groups.append(group)
        for f in members:
            f.group_id = group.id
            done.add(f.id)

    for f in boxes:
        f.label, f.label_confidence = _option(page, f, False), 0.95

    rows: dict[int, list[FormField]] = defaultdict(list)
    for f in boxes:
        rows[page.at[f.id][0]].append(f)

    # Bare boxes in columns take their names from the top of the column.
    for n, members in rows.items():
        for run in _bare_runs(page, n, members):
            names = _column_names(page, n, run)
            if names:
                for f, name in zip(run, names):
                    f.label = name
                k = page.at[run[0].id][1]
                asked = page.left(n, k)
                before = page.rows[n].items[k - 1].field if k else None
                if not asked and before and before.kind != "checkbox":
                    asked = page.left(n, page.at[before.id][1])
                label = re.sub(r"[\s.\u2026]{2,}$", "", _text(asked))
                up = page.above(n, asked[0].box[0], asked[-1].box[2]) if asked else None
                if label.startswith("(") and up is not None:
                    above = page._run(up, asked[0].box[0], asked[-1].box[2])
                    label = re.sub(r"[\s.\u2026]{2,}", " ", _text(above)) + " " + label
                add(run, label, {x.lower() for x in names} <= {"yes", "no", "na", "n/a"}, 0.9)

    # Yes and No side by side answer whatever is asked to their left.
    for n, members in rows.items():
        for a, b in pairwise(members):
            if a.id in done or b.id in done:
                continue
            first, second = _option(page, a, True), _option(page, b, True)
            if (first.lower(), second.lower().split(" ")[0]) == ("yes", "no"):
                a.label, b.label = "Yes", "No"
                asked = page.left(n, page.at[a.id][1])
                blank = page.rows[n].items[page.at[a.id][1] - 1] if page.at[a.id][1] else None
                if not asked and blank and blank.field and blank.field.kind != "checkbox":
                    asked = page.left(n, page.at[blank.field.id][1])
                others = [f for f in members if f.id not in done and page.at[f.id] < page.at[a.id]]
                if others and asked and page.left(n, page.at[others[0].id][1]):
                    asked = page.left(n, page.at[others[0].id][1])
                x0 = asked[0].box[0] if asked else page.box[a.id][0] - 300
                x1 = asked[-1].box[2] if asked else page.box[a.id][0]
                inside = asked and asked[0] is not page.rows[n].items[0]
                text = _text(asked)
                label = text if inside and text else page.lead_in(n, text, x0, x1)
                add([a, b], label, True, 0.9)

    # "-----(Check one.)-----" marks out its choices exactly.
    for n, x0, x1, text in page.brackets:
        if not (ONE.search(text) or ANY.search(text)):
            continue
        near = [m for m in (n, n - 1) if any(f.id not in done for f in rows.get(m, []))]
        members = [
            f
            for f in (rows[near[0]] if near else [])
            if f.id not in done and x0 - 14 < page.box[f.id][0] < x1 + 4
        ]
        # The dashes may start under the first choice's words, well to the right of its box.
        if members and not any(abs(page.box[f.id][0] - x0) < 14 for f in members):
            row = [f for f in rows[near[0]] if f.id not in done]
            before = [f for f in row if x0 - 60 < page.box[f.id][0] <= x0 - 14]
            members = before[-1:] + members
        if len(members) > 1:
            _in_sentence(page, members, bool(ONE.search(text)), add)

    # "SELLER(S) is/are: ______, (Check one.)" asks about the choices on the next line.
    for n, row in rows.items():
        members = [f for f in row if f.id not in done]
        up = page.above(n, page.box[members[0].id][0] - 30, 1e4) if len(members) > 1 else None
        if up is None or not any(i.field for i in page.rows[up].items):
            continue
        items = page.rows[up].items
        last = max(i for i, item in enumerate(items) if item.field)
        if not ONE.search(_text(items[last + 1 :])):
            continue
        for f in members:
            f.label = _option(page, f, True) or f.label
        first = next(i for i, item in enumerate(items) if item.field)
        add(members, _text(items[:first]), True, 0.9)

    # "(Check one.)" in the text above applies to the choices that follow.
    for n in sorted(rows):
        members = [f for f in rows[n] if f.id not in done]
        if not members:
            continue
        m = page.above(n, page.box[members[0].id][0] - 30, 1e4)
        heading = page.rows[m] if m is not None else None
        text = heading.text if heading else ""
        if not (ONE.search(text) or ANY.search(text)) or any(i.field for i in heading.items):
            continue
        members = _following(page, rows, n, members, done)
        if len(members) > 1:
            x0 = heading.items[0].box[0]
            for f in members:
                if len(rows[page.at[f.id][0]]) > 1:
                    f.label = _option(page, f, True) or f.label
            heads = [
                i
                for i in heading.items
                if re.match(r"\(?(?:check|choose|select|mark)$", i.text, re.IGNORECASE)
            ]
            if len(heads) > 1:
                for head, after in zip(heads, [*heads[1:], None]):
                    edge = after.box[0] - 20 if after else 1e4
                    part = [f for f in members if head.box[0] - 20 <= page.box[f.id][0] < edge]
                    up = page.above(m, head.box[0], head.box[0] + 60)
                    name = (
                        _text(page._run(up, head.box[0], head.box[0] + 60))
                        if up is not None
                        else ""
                    )
                    if part:
                        add(part, name, bool(ONE.search(text)), 0.85)
                continue
            whole = INSTRUCTION.sub("", text).strip()
            if len(whole) < 4:
                up = page.above(m, x0, x0 + 300)
                whole, m = (page.rows[up].text, up) if up is not None else ("", m)
            label = _strip_marker(page.lead_in(m, whole, x0, x0 + 300))[1]
            add(members, label, bool(ONE.search(text)), 0.85)

    # Choices side by side without instructions, then short lists of single lines.
    for members in rows.values():
        members = [f for f in members if f.id not in done]
        if len(members) > 1 and not any(BLANK in f.label for f in members):
            asked = _text(page.left(page.at[members[0].id][0], page.at[members[0].id][1]))
            _in_sentence(page, members, bool(ONE.search(asked)), add)
    column: list[FormField] = []
    for n in [*sorted(rows), 10**6]:
        alone = [f for f in rows.get(n, []) if f.id not in done]
        same = (
            column
            and len(alone) == len(rows[n]) == 1
            and n - page.at[column[-1].id][0] == 1
            and abs(page.box[alone[0].id][0] - page.box[column[-1].id][0]) < 3
            and not any(i.field and i.field.kind != "checkbox" for i in page.rows[n].items)
        )
        if same:
            column += alone
            continue
        if len(column) > 1:
            start = page.at[column[0].id][0]
            x0 = page.box[column[0].id][0]
            add(column, _strip_marker(page.lead_in(start, "", x0, x0 + 300))[1], False, 0.6)
        plain = len(alone) == 1 == len(rows[n]) and not any(
            i.field and i.field.kind != "checkbox" for i in page.rows[n].items
        )
        column = alone if plain else []
    return groups


def _bare_runs(page: Page, n: int, members: list[FormField]) -> list[list[FormField]]:
    """Two or more boxes in a row with nothing between them."""
    runs: list[list[FormField]] = []
    for f in members:
        k = page.at[f.id][1]
        last = page.rows[n].items[k - 1].field if k else None
        if runs and last is runs[-1][-1] and page.box[f.id][0] - page.box[last.id][2] < 20:
            runs[-1].append(f)
        else:
            runs.append([f])
    return [r for r in runs if len(r) > 1]


def _column_names(page: Page, n: int, run: list[FormField]) -> list[str]:
    centers = [(page.box[f.id][0] + page.box[f.id][2]) / 2 for f in run]
    for row in reversed(page.rows[:n]):
        names = [
            next((i.text for i in row.items if not i.field and i.box[0] - 4 < c < i.box[2] + 4), "")
            for c in centers
        ]
        words = [i for i in row.items if not i.field]
        if all(names) and len(set(names)) == len(names) and len(words) <= 3 * len(run):
            return names if all(re.fullmatch(r"[A-Z][\w/]{0,14}", x) for x in names) else []
    return []


def _following(page, rows, n, members, done) -> list[FormField]:
    """Choices under one instruction, down to the first text that starts something else."""
    x0 = page.box[members[0].id][0]
    out = list(members)
    for m in range(n + 1, len(page.rows)):
        row = page.rows[m]
        if row.y - page.rows[m - 1].y > 34 or ONE.search(row.text) or ANY.search(row.text):
            break
        new = [f for f in rows.get(m, []) if f.id not in done]
        if new:
            if abs(page.box[new[0].id][0] - x0) > 3 or re.match(
                r"if checked", new[0].label, re.IGNORECASE
            ):
                break
            out += new
        elif row.items[0].box[0] < x0 + 6 and not re.match(r"^(?:OR|AND|or|and)\b\W*$", row.text):
            break
    return out


def _in_sentence(page: Page, members: list[FormField], exclusive: bool, add) -> None:
    """Choices printed inside a sentence. The rest of the sentence is the question."""
    n, k = page.at[members[0].id]
    before = page.left(n, k)
    for f in members:
        f.label = _option(page, f, True) or f.label
        f.label_confidence = 0.95 if f.label else 0.0
    last = members[-1]
    tail = _text([i for i in page.rows[n].items[page.at[last.id][1] + 1 :]])
    tail = tail[len(last.label) :] if tail.startswith(last.label) else ""
    lead = _text(before)
    tail = _first_sentence(tail.strip(" ,"), 90)
    if before:
        x0 = before[0].box[0]
        first = page.rows[n].items.index(before[0])
        other = page.rows[n].items[first - 1].field if first else None
        if other and other.kind == "checkbox":  # "[ ] IS [ ] IS NOT contingent upon [ ] BUYER"
            option = _short(lead)
            lead = lead[len(option) :].strip() if lead.startswith(option) else lead
        else:
            lead = page.lead_in(n, lead, x0, x0 + 300)
    else:
        x0 = page.box[members[0].id][0]
        up = page.above(n, x0, x0 + 300)
        upper = page.rows[up].text if up is not None else ""
        if (
            upper
            and not re.search(r"[.;?!)]$|___$", upper)
            and not any(i.field for i in page.rows[up].items)
        ):
            lead = page.lead_in(up, upper, x0, x0 + 300)
    if not re.search(r"\w{2}", lead + tail):
        lead = page.lead_in(n, "", x0, x0 + 300)
        up = page.above(n, x0, x0 + 150)
        if (
            not lead and up is not None
        ):  # "Water heater ......[ ]" and below it "[ ] Rented [ ] Owned"
            row = page.rows[up].items
            stop = next((j for j, i in enumerate(row) if i.field and i.box[0] > x0), len(row))
            words = [i for i in row[:stop] if not i.field and i.box[0] > x0 - 40]
            lead = re.sub(r"[\s.\u2026]{2,}$", "", _text(words))
    label = f"{_strip_marker(lead)[1]} {BLANK} {tail}" if lead and tail else lead or tail
    add(members, label, exclusive, 0.85 if label else 0.0)
