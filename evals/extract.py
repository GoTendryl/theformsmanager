"""Measure reading completed forms back, on copies this script fills in itself.

Every blank gets a different made-up value, so a value read from the wrong blank shows up. Copies
are read as digital PDFs and as simulated scans. See evals/README.md.
"""

import argparse
import io
import json
import os
import random
import string
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter
from pypdf import PdfReader, PdfWriter
from run import scan as mild_scan

from formsmanager.answers import AnswerError
from formsmanager.fill import fill, overlay
from formsmanager.pdf import render
from formsmanager.schema import Form

# "tune" and "loose" are for tuning. Look at "held" only when the reader is finished. The spacing
# check was widened after that, and "held-again-loose" was made to judge that. Reading real copies
# then led to larger changes, which "held-third-loose" was made to judge.
# In the loose sets the values sit up to 3 points away from where fill() would put them.
SETS = {
    "tune": range(1, 9),
    "loose": range(51, 57),
    "held": range(101, 109),
    "held-loose": range(151, 157),
    "held-again-loose": range(201, 209),
    "held-third-loose": range(301, 309),
}
CONDITIONS = ("digital", "mild", "skewed", "low", "poor")
FONTS = {
    "tune": [None, "arial.ttf", "times.ttf", "cour.ttf"],
    "held": [None, "calibri.ttf", "georgia.ttf", "verdana.ttf", "times.ttf", "cour.ttf"],
}
MARKS = ("cross", "tick", "small cross", "blob")

FIRST = [
    "Ada",
    "Boris",
    "Carmen",
    "Dmitri",
    "Elena",
    "Farid",
    "Greta",
    "Hugo",
    "Imani",
    "Jonas",
    "Keiko",
    "Liam",
    "Marisol",
    "Nadia",
    "Oskar",
    "Priya",
    "Quentin",
    "Rosa",
    "Stefan",
    "Tova",
    "Uma",
    "Viktor",
    "Wendy",
    "Xavier",
    "Yusuf",
    "Zelda",
]
LAST = [
    "Abbott",
    "Brennan",
    "Castellanos",
    "Dvorak",
    "Eriksen",
    "Fitzgerald",
    "Gunderson",
    "Hallström",
    "Ibrahim",
    "Jorgensen",
    "Kowalski",
    "Lindqvist",
    "McAllister",
    "Nguyen",
    "O'Connor",
    "Pfeiffer",
    "Quigley",
    "Rasmussen",
    "Sørensen",
    "Thibault",
    "Underwood",
    "Vandenberg",
    "Whitfield",
    "Xiong",
    "Yamamoto",
    "Zimmerman",
]
STREETS = [
    "Birch",
    "Cedar",
    "Dogwood",
    "Elm",
    "Fernwood",
    "Gladstone",
    "Hawthorne",
    "Ivy",
    "Juniper",
    "Kingfisher",
    "Larkspur",
    "Maple",
    "Nicollet",
    "Orchard",
    "Pinehurst",
    "Quarry",
    "Ridgeway",
    "Sycamore",
    "Tamarack",
    "Upland",
    "Vernon",
    "Willow",
]
WAYS = ["Ave", "St", "Rd", "Ln", "Blvd", "Ct", "Dr", "Way", "Trail", "Pkwy"]
PLACES = [
    "Albertville",
    "Bemidji",
    "Chaska",
    "Duluth",
    "Edina",
    "Faribault",
    "Glencoe",
    "Hibbing",
    "Isanti",
    "Jordan",
    "Kasson",
    "Lakeville",
    "Mankato",
    "Northfield",
    "Owatonna",
    "Plymouth",
    "Rochester",
    "Shakopee",
    "Tofte",
    "Waconia",
    "Zumbrota",
]
THINGS = [
    "washer",
    "dryer",
    "refrigerator",
    "workbench",
    "gazebo",
    "hot",
    "tub",
    "garden",
    "shed",
    "snow",
    "blower",
    "riding",
    "mower",
    "patio",
    "set",
    "wall",
    "mirror",
    "chandelier",
    "wine",
    "cooler",
    "pool",
    "table",
    "play",
    "structure",
    "water",
    "softener",
    "curtain",
    "rods",
    "firewood",
    "generator",
    "dock",
    "lift",
    "paddle",
    "board",
    "storage",
    "shelves",
    "freezer",
    "dehumidifier",
    "sump",
    "pump",
]
JOINERS = [
    "and",
    "or",
    "with",
    "near the",
    "except the",
    "plus",
    "including",
    "in the garage",
    "by closing",
]
ONES = [
    "Zero",
    "One",
    "Two",
    "Three",
    "Four",
    "Five",
    "Six",
    "Seven",
    "Eight",
    "Nine",
    "Ten",
    "Eleven",
    "Twelve",
    "Thirteen",
    "Fourteen",
    "Fifteen",
    "Sixteen",
    "Seventeen",
    "Eighteen",
    "Nineteen",
]
TENS = ["-", "-", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]


def spell(n):
    if n < 20:
        return ONES[n]
    if n < 100:
        return TENS[n // 10] + (f"-{ONES[n % 10]}" if n % 10 else "")
    if n < 1000:
        return f"{ONES[n // 100]} Hundred" + (f" {spell(n % 100)}" if n % 100 else "")
    return f"{spell(n // 1000)} Thousand" + (f" {spell(n % 1000)}" if n % 1000 else "")


def guess_kind(field):
    label = field.label.lower()
    if field.value_type in ("date", "phone", "email"):
        return field.value_type
    for kind, cues in {
        "percent": ("percent",),
        "zip": ("zip",),
        "address": ("located at", "address"),
        "city": ("city of", "city", "county"),
        "name": ("name", "buyer", "seller", "licensee", "holder"),
    }.items():
        if any(c in label for c in cues) and not (kind == "name" and field.value_type == "number"):
            return kind
    return "money" if field.value_type == "number" else "words"


def make_value(kind, room, rng):
    """A made-up value of about `room` characters at most, and its normalised form if it has one."""
    r = rng
    if kind == "date":
        y, m, d = r.randint(2025, 2031), r.randint(1, 12), r.randint(1, 28)
        month = "January February March April May June July August September October November "
        month = (month + "December").split()[m - 1]
        styles = [f"{m:02}/{d:02}/{y}", f"{m}/{d}/{y}", f"{m}/{d}/{y % 100:02}"]
        styles += [f"{month} {d}, {y}", f"{month[:3]} {d}, {y}", f"{m:02}-{d:02}-{y}"]
        return r.choice([s for s in styles if len(s) <= max(room, 8)]), f"{y}-{m:02}-{d:02}"
    if kind == "money":
        n = r.choice([r.randint(100, 9999), r.randint(10000, 999999), r.randint(10, 999) * 1000])
        cents = r.choice([None, 0, r.randint(1, 99)])
        text = f"{n:,}" if r.random() < 0.85 else str(n)
        text += "" if cents is None else f".{cents:02}"
        return ("$" if r.random() < 0.15 else "") + text, f"{n}.{cents or 0:02}"
    if kind == "amount in words":
        n = r.randint(1, 999) * r.choice([100, 500, 1000])
        n = n if n < 1_000_000 else 750_000
        tail = r.choice(["", " and 00/100"])
        return spell(n) + tail, f"{n}.00"
    if kind == "percent":
        v = r.choice([str(r.randint(1, 100)), f"{r.uniform(1, 99):.1f}", f"{r.uniform(1, 9):.3f}"])
        return v, v
    if kind == "small number":
        return str(r.randint(1, 60)), None
    if kind == "zip":
        return f"5{r.randint(5000, 6799)}" + (
            f"-{r.randint(1000, 9999)}" * (r.random() < 0.2)
        ), None
    if kind == "phone":
        a, b, c = r.randint(201, 989), r.randint(200, 999), r.randint(0, 9999)
        style = r.choice(["({}) {}-{:04}", "{}-{}-{:04}", "{}.{}.{:04}"])
        return style.format(a, b, c), f"+1{a}{b}{c:04}"
    if kind == "email":
        return f"{r.choice(FIRST)}.{r.choice(LAST)}{r.randint(1, 99)}@example.com".lower(), None
    if kind == "address":
        text = f"{r.randint(10, 19999)} {r.choice(STREETS)} {r.choice(WAYS)}"
        if r.random() < 0.4:
            text += (
                f" {r.choice(['#', 'Unit ', 'Apt '])}{r.randint(1, 480)}{r.choice(['', 'B', 'C'])}"
            )
        if len(text) + 20 < room and r.random() < 0.7:
            text += f", {r.choice(PLACES)}, MN 5{r.randint(5000, 6799)}"
        return text, None
    if kind == "city":
        return r.choice(PLACES) + r.choice(["", "", " Township", " Heights", " Park"]), None
    if kind == "name":
        text = f"{r.choice(FIRST)} {r.choice(['', '', r.choice(string.ascii_uppercase) + '. '])}"
        text += r.choice(LAST)
        if room > 60 and r.random() < 0.6:
            text += f" and {r.choice(FIRST)} {r.choice(LAST)}"
        return text, None
    want, text = room * r.uniform(0.25, 0.95), r.choice(THINGS).capitalize()
    while len(text) < want:
        extra = r.choice([r.choice(THINGS), r.choice(JOINERS), str(r.randint(2, 990)), "(2)"])
        text += (r.choice([", ", " ", " "])) + extra
    return text, None


def answer(form, hints, seed, squeeze):
    """Answers for one copy, all different, and the key to mark the results with."""
    rng = random.Random(seed)
    lines = Counter(f.continues for f in form.fields if f.continues)
    apart = {i for i, h in hints.items() if h.get("separate")}
    given, key, used = {}, {}, set()
    marked = {}
    for f in form.fields:
        width = (f.bbox[2] - f.bbox[0]) * 612
        if f.kind == "signature":
            key[f.id] = {"kind": "signature", "present": rng.random() < 0.6}
        elif f.kind == "text" and (not f.continues or f.id in apart):
            linked = [g for g in form.fields if g.continues == f.id and g.id not in apart]
            width += sum((g.bbox[2] - g.bbox[0]) * 612 for g in linked) * 0.8
            if rng.random() < 0.15:
                key[f.id] = {"kind": "text", "text": None}
                continue
            kind = hints.get(f.id, {}).get("kind") or guess_kind(f)
            while True:
                room = int(width / 6.3 * squeeze.get(f.id, 1))
                text, value = make_value(kind, room, rng)
                if text not in used and (len(text) <= max(room, 5) or rng.random() < 0.01):
                    break
            used.add(text)
            given[f.id] = text
            key[f.id] = {"kind": "text", "text": text, "value": value, "type": kind}
        elif f.kind == "checkbox":
            marked[f.id] = False
    assert lines or not apart
    for g in form.groups:
        members = [m.id for m in form.members(g.id)]
        if g.exclusive:
            roll = rng.random()
            picks = 0 if roll < 0.15 else 2 if roll > 0.96 else 1
            chosen = rng.sample(members, picks)
        else:
            chosen = [m for m in members if rng.random() < 0.45]
        marked |= dict.fromkeys(chosen, True)
    for f in form.fields:
        if f.kind == "checkbox":
            if not f.group_id:
                marked[f.id] = rng.random() < 0.5
            key[f.id] = {"kind": "checkbox", "marked": marked[f.id], "group": f.group_id}
    return given, marked, key


def draw_marks(pdf, form, marked, key, style, rng):
    """Marks other than the neat cross that fill() draws, and scribbled signatures."""
    writer = PdfWriter(clone_from=str(pdf))
    for page in range(form.page_count):

        def draw(c, w, h, page=page):
            c.setLineCap(1)
            for f in form.fields:
                x0, y0, x1, y1 = f.bbox
                x0, x1, y0, y1 = x0 * w, x1 * w, (1 - y1) * h, (1 - y0) * h
                if f.page != page:
                    continue
                if f.kind == "signature" and key[f.id]["present"]:
                    c.setLineWidth(1.1)
                    p, x = c.beginPath(), x0 + 8
                    p.moveTo(x, y0 + 5)
                    while x < x0 + rng.uniform(70, 130):
                        x += rng.uniform(4, 9)
                        ys = [y0 + rng.uniform(1, 18) for _ in range(3)]
                        p.curveTo(x - 6, ys[0], x + 3, ys[1], x, ys[2])
                    c.drawPath(p)
                elif f.kind == "checkbox" and marked[f.id] and style != "cross":
                    cx, cy = (x0 + x1) / 2 + rng.uniform(-1, 1), (y0 + y1) / 2 + rng.uniform(-1, 1)
                    r = (x1 - x0) / 2
                    c.setLineWidth(1.2)
                    if style == "tick":
                        c.lines(
                            [
                                (cx - 0.5 * r, cy, cx - 0.1 * r, cy - 0.6 * r),
                                (cx - 0.1 * r, cy - 0.6 * r, cx + 0.9 * r, cy + 1.1 * r),
                            ]
                        )
                    elif style == "small cross":
                        s = 0.35 * r
                        c.lines(
                            [(cx - s, cy - s, cx + s, cy + s), (cx - s, cy + s, cx + s, cy - s)]
                        )
                    else:
                        c.circle(cx, cy, 0.4 * r, stroke=0, fill=1)

        overlay(writer, page, draw)
    with open(pdf, "wb") as stream:
        writer.write(stream)


def rough_scan(image, rng, tilt, shift, scale, blur, noise, quality):
    """A careless scan: turned, moved, resized, softened and compressed."""
    w, h = image.size
    a = np.radians(tilt)
    s = scale
    c, d = np.cos(a) / s, np.sin(a) / s
    mx, my = w * (0.5 + shift[0]), h * (0.5 + shift[1])
    matrix = (c, d, w / 2 - c * mx - d * my, -d, c, h / 2 + d * mx - c * my)
    image = image.convert("L").transform(
        (w, h), Image.Transform.AFFINE, matrix, Image.Resampling.BICUBIC, fillcolor=255
    )
    image = image.filter(ImageFilter.GaussianBlur(blur))
    pixels = np.asarray(image, dtype=np.float32) * rng.uniform(0.8, 0.95) + rng.uniform(8, 25)
    pixels += np.random.default_rng(rng.randrange(2**31)).normal(0, noise, pixels.shape)
    buffer = io.BytesIO()
    Image.fromarray(pixels.clip(0, 255).astype("uint8")).save(buffer, "JPEG", quality=quality)
    return Image.open(buffer).convert("L")


def photograph(pdf, out, condition, seed):
    rng = random.Random(f"{seed}{condition}")
    dpi = {"mild": 200, "skewed": 200, "low": 150, "poor": 100}[condition]
    pages = []
    for n in range(len(PdfReader(pdf).pages)):
        image = render(pdf, n, dpi)
        if condition == "mild":
            pages.append(mild_scan(image, seed))
            continue
        far = condition == "skewed"
        limit = 3 if far else 1
        pages.append(
            rough_scan(
                image,
                rng,
                tilt=rng.uniform(1.5, limit) * rng.choice([-1, 1]) if far else rng.uniform(-1, 1),
                shift=(rng.uniform(-0.02, 0.02), rng.uniform(-0.02, 0.02)),
                scale=rng.uniform(0.94, 1.03),
                blur={"skewed": 0.6, "low": 0.5, "poor": 0.35}[condition],
                noise=rng.uniform(3, 8),
                quality=rng.randint(50, 75),
            )
        )
    pages[0].save(out, save_all=True, append_images=pages[1:], resolution=dpi)


def make_copy(job):
    blank, schema, hints, out, which, n = job
    form = Form.load(schema)
    names, seed = FONTS["held" if which.startswith("held") else "tune"], SETS[which][n]
    font = names[n % len(names)]
    font = font and Path(os.environ.get("FORMS_FONTS", "C:/Windows/Fonts")) / font
    style = MARKS[n % len(MARKS)]
    loose = form.model_copy(deep=True)
    for g in loose.groups:
        g.exclusive = False  # So that a copy can hold two marks where one is allowed.
    if which.endswith("loose"):
        rng = random.Random(-seed)
        for f in loose.fields:
            if f.kind == "text":
                x0, y0, x1, y1 = f.bbox
                right, down = rng.uniform(0, 6) / 612, rng.uniform(-3, 3) / 792
                f.bbox = (x0 + right, y0 + down, x1, y1 + down)
    squeeze = {}
    path = out / f"{which}{seed}.pdf"
    while True:
        given, marked, key = answer(form, hints, seed, squeeze)
        ticks = {i: True for i, m in marked.items() if m} if style == "cross" else {}
        try:
            fill(blank, loose, given | ticks, path, font)
            break
        except AnswerError as e:
            for problem in e.problems:
                i = problem.split(":")[0]
                squeeze[i] = squeeze.get(i, 1) * 0.85
    draw_marks(path, form, marked, key, style, random.Random(seed))
    path.with_suffix(".key.json").write_text(json.dumps(key, indent=1, ensure_ascii=False), "utf-8")
    for condition in CONDITIONS[1:]:
        photograph(path, out / f"{which}{seed}.{condition}.pdf", condition, seed)
    return path


def read_copy(job):
    import cv2

    from formsmanager.extract import extract

    blank, schema, out, name, condition = job
    cv2.setNumThreads(1)
    pdf = out / (f"{name}.pdf" if condition == "digital" else f"{name}.{condition}.pdf")
    result = extract(pdf, blank, Form.load(schema))
    result_path = out / f"{name}.{condition}.values.json"
    result_path.write_text(json.dumps(result, indent=1, ensure_ascii=False), "utf-8")
    return result


def grade(result, key):
    """Counts, and a note for everything that was not read exactly right."""
    n, notes = Counter(), []
    by_id = {v["id"]: v for v in result["values"]}
    texts = {i: k["text"] for i, k in key.items() if k["kind"] == "text" and k["text"]}
    for i, k in key.items():
        if k["kind"] == "text":
            v = by_id[i]
            got, flagged = v["raw"], bool(v["problems"]) or v["status"] not in ("read", "empty")
            n["text"] += 1
            n["text flagged"] += flagged
            n["filled"] += k["text"] is not None
            if (got or None) == k["text"]:
                n["text right"] += 1
                n["filled right"] += k["text"] is not None
                n["right but flagged"] += flagged
                if k.get("value"):
                    n["normalised"] += 1
                    good = v["value"] == k["value"]
                    n["normalised right"] += good
                    if not good:
                        notes.append(
                            f"{i} NORMALISED {v['value']!r} WANT {k['value']!r} from {got!r}"
                        )
                        n["normalised wrong, not flagged"] += not flagged
                continue
            own = SequenceMatcher(None, got or "", k["text"] or "").ratio()
            moved = got and any(
                j != i and SequenceMatcher(None, got, t).ratio() > max(0.8, own)
                for j, t in texts.items()
            )
            n["wrong place"] += bool(moved)
            spaces = got and k["text"] and got.replace(" ", "") == k["text"].replace(" ", "")
            n["only spacing wrong"] += bool(spaces)
            n["text wrong, not flagged"] += not flagged
            state = "flagged" if flagged else "SILENT"
            notes.append(f"{i} {state} got {got!r} want {k['text']!r} {v['confidence']}")
        elif k["kind"] == "signature":
            n["signatures"] += 1
            v = by_id[i]
            right = v["value"] == ("present" if k["present"] else "absent")
            n["signatures right"] += right
            if not right:
                n["signatures wrong, not flagged"] += not v["problems"]
                notes.append(f"{i} signature {v['value']} want present={k['present']}")
    groups = {}
    for i, k in key.items():
        if k["kind"] == "checkbox":
            groups.setdefault(k["group"] or i, {})[i] = k["marked"]
    for g, want in groups.items():
        v = by_id[g]
        got = {o["id"]: o["marked"] for o in v["options"]} if "options" in v else {g: v["value"]}
        flagged = bool(v["problems"]) or v["status"] not in ("read", "empty")
        clash = v.get("choose") == "one" and sum(want.values()) > 1
        n["conflicts"] += clash
        n["conflicts reported"] += clash and v["status"] == "conflict" and v["value"] is None
        for i, m in want.items():
            n["boxes"] += 1
            n["boxes right"] += got[i] is m
            if got[i] is not m:
                n["boxes wrong, not flagged"] += not flagged
                notes.append(f"{i} box {got[i]} want {m} {'flagged' if flagged else 'SILENT'}")
    return n, notes


COLUMNS = (
    "text",
    "text right",
    "filled",
    "filled right",
    "only spacing wrong",
    "text flagged",
    "right but flagged",
    "wrong place",
    "text wrong, not flagged",
    "normalised",
    "normalised right",
    "normalised wrong, not flagged",
    "boxes",
    "boxes right",
    "boxes wrong, not flagged",
    "conflicts",
    "conflicts reported",
    "signatures",
    "signatures right",
    "signatures wrong, not flagged",
)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("blank", type=Path)
    parser.add_argument("schema", type=Path)
    parser.add_argument(
        "out", type=Path, help="folder for copies, keys and results; keep it private"
    )
    parser.add_argument("--set", choices=SETS, default="tune")
    parser.add_argument("--hints", type=Path, help="JSON of field id to kind of value")
    parser.add_argument("--condition", choices=CONDITIONS, action="append")
    parser.add_argument("--remake", action="store_true", help="make the copies again")
    parser.add_argument("-v", "--verbose", action="store_true", help="list what went wrong")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    hints = json.loads(args.hints.read_text("utf-8")) if args.hints else {}
    os.environ.setdefault("FORMS_THREADS", "1")
    copies = [f"{args.set}{seed}" for seed in SETS[args.set]]
    conditions = args.condition or CONDITIONS

    totals = {c: Counter() for c in conditions}
    with ProcessPoolExecutor(min(24, os.cpu_count() or 1)) as pool:
        if args.remake or not all((args.out / f"{c}.pdf").exists() for c in copies):
            jobs = [
                (args.blank, args.schema, hints, args.out, args.set, n) for n in range(len(copies))
            ]
            list(pool.map(make_copy, jobs))
        jobs = [(args.blank, args.schema, args.out, c, k) for k in conditions for c in copies]
        for (*_, copy, condition), result in zip(jobs, pool.map(read_copy, jobs)):
            key = json.loads((args.out / f"{copy}.key.json").read_text("utf-8"))
            n, notes = grade(result, key)
            totals[condition] += n
            for note in notes if args.verbose else ():
                print(f"{copy} {condition}: {note}")
    print(f"{args.set}: {len(copies)} copies".ljust(32), *(c.rjust(9) for c in conditions))
    for column in COLUMNS:
        print(column.ljust(32), *(str(totals[c][column]).rjust(9) for c in conditions))
    summary = {c: {k: totals[c][k] for k in COLUMNS} for c in conditions}
    (args.out / f"summary.{args.set}.json").write_text(json.dumps(summary, indent=1), "utf-8")


if __name__ == "__main__":
    main()
