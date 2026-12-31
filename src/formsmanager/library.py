"""The mapped forms on this computer, and which of them a completed copy is."""

from __future__ import annotations

import re
from collections import Counter
from functools import cached_property
from pathlib import Path

from .align import Code, find_code
from .pdf import Word, digital_words, file_sha256, geometries, render
from .schema import Form
from .text import ocr_words

SUFFIX = ".schema.json"
# Share of a blank form's different words that must be on the copy, if there is no form code.
ENOUGH_WORDS = 0.8
FIRST_PAGES = 3
FEW_WORDS = 60  # A page with no more words than this in its text layer is taken for a scan.


class Library:
    """Pairs each map in one folder with the blank PDF it was made from in another."""

    def __init__(self, schemas: str | Path, blanks: str | Path):
        pdfs = {file_sha256(p): p for p in sorted(Path(blanks).glob("*.pdf"))}
        self.forms: dict[str, tuple[Path, Path]] = {}
        self.without_blank: list[str] = []
        for path in sorted(Path(schemas).glob(f"*{SUFFIX}")):
            name = path.name.removesuffix(SUFFIX)
            blank = pdfs.get(Form.load(path).source_sha256)
            if blank:
                self.forms[name] = (path, blank)
            else:
                self.without_blank.append(name)

    def titles(self) -> dict[str, str]:
        return {name: title(name) for name in self.forms}

    @cached_property
    def _print(self) -> tuple[dict[tuple[str, str], str], dict[str, set[str]]]:
        """The form codes, and the words printed on the first pages, of every form."""
        codes, words = {}, {}
        for name, (_, blank) in self.forms.items():
            words[name] = set()
            for number, geometry in enumerate(geometries(blank)):
                page = digital_words(blank, number, geometry)
                if number < FIRST_PAGES:
                    words[name] |= _different(page)
                if code := find_code(page):
                    codes[code.name, code.revision] = name
        return codes, words

    def identify(self, completed: str | Path) -> str | None:
        """The form most pages belong to, judged by the code in the footer or else by the words.

        This only suggests which map to use. The reader then checks every page against the blank.
        """
        codes, words = self._print
        by_name = {name: form for (name, _), form in codes.items()}
        votes: Counter[str] = Counter()
        pages = [
            (n, g, digital_words(completed, n, g)) for n, g in enumerate(geometries(completed))
        ]
        for number, _, page in pages:
            code = find_code(page) if len(page) > FEW_WORDS else _scanned_code(completed, number)
            # Another revision still names the form. The reader then refuses the page and says so.
            if code and (form := codes.get((code.name, code.revision)) or by_name.get(code.name)):
                votes[form] += 1
                if len(page) <= FEW_WORDS and votes[form] == 2:
                    break  # Scans are slow to look at, and two pages settle it.
        if votes:
            return votes.most_common(1)[0][0]

        text: set[str] = set()
        for number, _, page in pages[:FIRST_PAGES]:
            text |= _different(
                page
                if len(page) > FEW_WORDS
                else ocr_words(render(completed, number, 200).convert("RGB"))
            )
        fits = {
            name: len(w & text) / len(w | text)
            for name, w in words.items()
            if len(w) >= 20 and len(w & text) >= ENOUGH_WORDS * len(w)
        }
        return max(fits, key=fits.get, default=None)


def title(name: str) -> str:
    text = re.sub(r"[-_]+", " ", name).strip()
    return text[:1].upper() + text[1:]


def _different(words: list[Word]) -> set[str]:
    return {w for x in words for w in re.findall(r"[a-z]{4,}", x.text.lower())}


def _scanned_code(path, number: int) -> Code | None:
    """Read only the foot of the page, which is where the code is."""
    image = render(path, number, 200).convert("RGB")
    top = 0.75
    foot = image.crop((0, int(image.height * top), image.width, image.height))
    return find_code(
        [
            Word(
                w.text,
                (
                    w.bbox[0],
                    top + w.bbox[1] * (1 - top),
                    w.bbox[2],
                    top + w.bbox[3] * (1 - top),
                ),
            )
            for w in ocr_words(foot)
        ]
    )
