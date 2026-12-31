"""Work out which page of a blank form a completed page is, and exactly where its print sits.

A completed copy has different bytes from the blank, so a file hash cannot identify it. The printed
words and lines can: they are the same on both, apart from scale, shift and tilt.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .pdf import PageGeometry, Word, digital_words, geometries, render
from .schema import BBox

BLANK_DPI = 200
LONG_SIDE = 3300  # A letter page at 300 dpi. Completed pages are drawn at about this size.
FEATURES = 3000
MIN_MATCHES = 40
MIN_SCORE = (
    0.90  # Share of the blank's printed words that must be found again on the completed page.
)
# Printed form codes such as "XX:FORM-3 (1/30)" or "XX:AB:FORM (1/30)": a name, the page number if
# there are several, and the revision.
CODE = re.compile(r"([A-Z]{2,4}[:-][A-Z][A-Z:-]*?)(?:-(\d{1,2}))?\s*\((\d{1,2}/\d{2,4})\)")


@dataclass(frozen=True)
class Code:
    name: str
    page: int
    revision: str
    bbox: BBox | None = None

    def __str__(self) -> str:
        return f"{self.name}-{self.page} ({self.revision})"

    def same_as(self, other: Code) -> bool:
        return (self.name, self.page, self.revision) == (other.name, other.page, other.revision)


def find_code(words: list[Word]) -> Code | None:
    """The form code printed in the bottom margin."""
    low = sorted((w for w in words if w.bbox[1] > 0.6), key=lambda w: (round(w.bbox[1], 2), w.bbox))
    for i, w in enumerate(low):
        for n in (1, 2, 3):
            part = low[i : i + n]
            if m := CODE.fullmatch(" ".join(x.text for x in part)):
                box = (
                    w.bbox[0],
                    min(x.bbox[1] for x in part),
                    part[-1].bbox[2],
                    max(x.bbox[3] for x in part),
                )
                return Code(m[1], int(m[2] or 1), m[3], box)
    return None


def flatten(gray: np.ndarray) -> np.ndarray:
    """Even out the paper, so shading and grey backgrounds do not count as ink."""
    small = cv2.resize(gray, None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA)
    paper = cv2.morphologyEx(small, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
    paper = cv2.GaussianBlur(paper, (0, 0), 8)
    paper = cv2.resize(paper, (gray.shape[1], gray.shape[0]), interpolation=cv2.INTER_LINEAR)
    return cv2.divide(gray, np.maximum(paper, 1), scale=255)


def ink(flat: np.ndarray) -> np.ndarray:
    """True where there is print or writing."""
    level, _ = cv2.threshold(flat, 0, 255, cv2.THRESH_OTSU)
    return flat < min(200.0, max(110.0, level))


def _features(gray: np.ndarray, scale: float):
    small = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    points, found = cv2.ORB_create(FEATURES, fastThreshold=10).detectAndCompute(small, None)
    return np.float32([p.pt for p in points]).reshape(-1, 2) / scale, found


class BlankPage:
    def __init__(self, path: str | Path, number: int, geometry: PageGeometry):
        self.path, self.number, self.geometry = path, number, geometry
        self.words = digital_words(path, number, geometry)
        self.code = find_code(self.words)
        self.gray = np.asarray(render(path, number, BLANK_DPI).convert("L"))
        self.ink = self.gray < 170
        self.points, self.found = _features(self.gray, 0.75)
        # Ruled lines are kept apart from words: other software drops the lines under long answers.
        self.lines = cv2.morphologyEx(
            self.ink.astype(np.uint8), cv2.MORPH_OPEN, np.ones((1, 45), np.uint8)
        )
        self.text = self.ink & ~(cv2.dilate(self.lines, np.ones((3, 1), np.uint8)) > 0)
        if self.text.sum() < 1000:
            self.text = self.ink

    @property
    def size(self) -> tuple[int, int]:
        return self.gray.shape[1], self.gray.shape[0]


def load_blank(path: str | Path) -> list[BlankPage]:
    return [BlankPage(path, n, g) for n, g in enumerate(geometries(path))]


class GivenPage:
    """One page of the completed copy, as a picture."""

    def __init__(self, path: str | Path, number: int, geometry: PageGeometry):
        self.number = number
        self.geometry = geometry
        dpi = min(600, max(36, round(LONG_SIDE / max(geometry.size) * 72)))
        self.gray = flatten(np.asarray(render(path, number, dpi).convert("L")))
        self.points, self.found = _features(self.gray, 1650 / max(self.gray.shape))


@dataclass
class Placement:
    """Where a blank page's print lies on a completed page."""

    blank: BlankPage
    given: GivenPage
    matrix: np.ndarray  # Blank pixels to completed pixels, 2 x 3.
    score: float

    @property
    def tilt(self) -> float:
        return math.degrees(math.atan2(self.matrix[1, 0], self.matrix[0, 0]))

    @property
    def scale(self) -> float:
        """Printed size compared with the blank, if the paper is the blank's size."""
        across = self.given.gray.shape[1] / self.blank.gray.shape[1]
        turned = abs(self.matrix[0, 0]) < abs(self.matrix[1, 0])
        if turned:
            across = self.given.gray.shape[0] / self.blank.gray.shape[1]
        return math.hypot(self.matrix[0, 0], self.matrix[1, 0]) / across

    def warp(self, box: BBox | None = None, zoom: float = 1.0) -> np.ndarray:
        """The completed page, or part of it, redrawn in the blank's frame."""
        w, h = self.blank.size
        x0, y0, x1, y1 = box or (0, 0, 1, 1)
        left, top = x0 * w, y0 * h
        size = max(1, round((x1 - x0) * w * zoom)), max(1, round((y1 - y0) * h * zoom))
        # Output pixel -> blank pixel -> completed pixel, sampled once to keep small print sharp.
        step = np.array([[1 / zoom, 0, left], [0, 1 / zoom, top], [0, 0, 1]])
        return cv2.warpAffine(
            self.given.gray,
            self.matrix @ step,
            size,
            flags=cv2.INTER_CUBIC | cv2.WARP_INVERSE_MAP,
            borderValue=255,
        )

    def to_blank(self, bbox: BBox) -> BBox:
        """Fractions of the completed page to fractions of the blank page."""
        h, w = self.given.gray.shape
        back = cv2.invertAffineTransform(self.matrix)
        x0, y0, x1, y1 = bbox
        corners = np.array([[x0, y0, 1], [x1, y0, 1], [x0, y1, 1], [x1, y1, 1]]) * (w, h, 1)
        out = corners @ back.T / self.blank.size
        return (*out.min(axis=0).tolist(), *out.max(axis=0).tolist())


def _plausible(matrix: np.ndarray | None) -> bool:
    """A scanner scales, shifts and turns a page. It does not shear or mirror it."""
    if matrix is None or not np.isfinite(matrix).all():
        return False
    a, b = matrix[:, 0], matrix[:, 1]
    na, nb = np.linalg.norm(a), np.linalg.norm(b)
    square = abs(float(a @ b)) < 0.03 * na * nb and 0.95 < na / max(nb, 1e-9) < 1.05
    return square and np.linalg.det(matrix[:, :2]) > 0 and 0.5 < na < 4


def _rough(blank: BlankPage, given: GivenPage) -> tuple[np.ndarray | None, int]:
    if blank.found is None or given.found is None or min(len(blank.found), len(given.found)) < 8:
        return None, 0
    pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(blank.found, given.found, k=2)
    good = [p[0] for p in pairs if len(p) == 2 and p[0].distance < 0.85 * p[1].distance]
    if len(good) < 8:
        return None, 0
    matrix, inliers = cv2.estimateAffinePartial2D(
        blank.points[[m.queryIdx for m in good]],
        given.points[[m.trainIdx for m in good]],
        ransacReprojThreshold=6,
        maxIters=5000,
        confidence=0.999,
    )
    return (matrix, int(inliers.sum())) if _plausible(matrix) else (None, 0)


def _refine(blank: BlankPage, given: GivenPage, matrix: np.ndarray, reach: int) -> np.ndarray:
    """Match small patches of print one by one, then fit the page to all of them."""
    moved = Placement(blank, given, matrix, 0).warp()
    w, h = blank.size
    here, there = [], []
    tw, th = 120, 60
    for y in range(reach, h - th - reach, th):
        for x in range(reach, w - tw - reach, tw):
            patch = blank.gray[y : y + th, x : x + tw]
            if not 0.04 < blank.ink[y : y + th, x : x + tw].mean() < 0.5 or patch.std() < 20:
                continue
            around = moved[y - reach : y + th + reach, x - reach : x + tw + reach]
            _, best, _, (dx, dy) = cv2.minMaxLoc(
                result := cv2.matchTemplate(around, patch, cv2.TM_CCOEFF_NORMED)
            )
            if best < 0.6 or not (0 < dx < 2 * reach and 0 < dy < 2 * reach):
                continue
            here.append((x + tw / 2, y + th / 2))
            there.append(
                (
                    x + tw / 2 + dx - reach + _peak(result[dy, dx - 1 : dx + 2]),
                    y + th / 2 + dy - reach + _peak(result[dy - 1 : dy + 2, dx]),
                )
            )
    if len(here) < 12:
        return matrix
    fix, _ = cv2.estimateAffine2D(np.float32(here), np.float32(there), ransacReprojThreshold=1.5)
    if fix is None:
        return matrix
    return matrix @ np.vstack([fix, [0, 0, 1]])


def _peak(three: np.ndarray) -> float:
    a, b, c = map(float, three)
    bend = a - 2 * b + c
    return 0.5 * (a - c) / bend if bend < 0 else 0.0


def agreement(blank: BlankPage, page: np.ndarray) -> float:
    """Share of the blank's printed words that are also on the page."""
    if page.mean() > 0.4:  # A nearly black page would agree with anything.
        return 0.0
    near = cv2.dilate(page.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    return float(near[blank.text].mean()) if blank.text.any() else 0.0


def print_left(blank: BlankPage, page: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The blank's print without any ruled line that is gone from the page, and those lines."""
    count, labels, stats, _ = cv2.connectedComponentsWithStats(blank.lines, connectivity=8)
    dark = cv2.dilate(page.astype(np.uint8), np.ones((5, 1), np.uint8)) > 0
    gone = np.zeros_like(blank.ink)
    for i in range(1, count):
        x, y, w, h, _ = stats[i]
        here = labels[y : y + h, x : x + w] == i
        # Writing that crosses the place of a missing line covers part of it, but never nearly all.
        if (dark[y : y + h, x : x + w] & here).any(axis=0).mean() < 0.85:
            gone[max(0, y - 2) : y + h + 2, x : x + w] = True
    return blank.ink & ~gone, gone


def missing_print(blank: BlankPage, page: np.ndarray) -> list[BBox]:
    """Places where the blank's words are not on the page: covered, cut off, or reworded."""
    near = cv2.dilate(page.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    w, h = blank.size
    printed = np.zeros_like(blank.ink)
    for word in blank.words:
        x0, y0, x1, y1 = word.bbox
        printed[int(y0 * h) : int(y1 * h) + 1, int(x0 * w) : int(x1 * w) + 1] = True
    printed &= blank.text
    out = []
    for y in range(0, h, 40):
        for x in range(0, w, 100):
            want = printed[y : y + 40, x : x + 100]
            if want.sum() > 200 and near[y : y + 40, x : x + 100][want].mean() < 0.6:
                out.append((x / w, y / h, min(1.0, (x + 100) / w), min(1.0, (y + 40) / h)))
    return out


def place(blank: BlankPage, given: GivenPage, rough: np.ndarray) -> Placement | None:
    matrix = rough
    for reach in (14, 6):
        matrix = _refine(blank, given, matrix, reach)
    if not _plausible(matrix):
        return None
    out = Placement(blank, given, matrix, 0)
    out.score = agreement(blank, ink(out.warp()))
    return out


def recognise(
    blanks: list[BlankPage], given: GivenPage, expected: int | None = None
) -> tuple[Placement | None, float]:
    """The blank page this is, judged by its print alone, and the best score any page reached."""
    best = None

    def attempt(blank: BlankPage, matrix: np.ndarray | None) -> bool:
        nonlocal best
        placed = place(blank, given, matrix) if matrix is not None else None
        if placed and (best is None or placed.score > best.score):
            best = placed
        # Pages of other forms with the same paragraphs reach about 0.7, never this.
        return best is not None and best.score > 0.97

    likely = [b for b in blanks if b.number == expected]
    if not any(attempt(b, _rough(b, given)[0]) for b in likely):
        tries = [(*_rough(b, given), b) for b in blanks if b not in likely]
        tries = [t for t in tries if t[1] >= MIN_MATCHES / 2]
        for matrix, _, blank in sorted(tries, key=lambda t: -t[1])[:3]:
            if attempt(blank, matrix):
                break
    if best is None:
        return None, 0.0
    return (best if best.score >= MIN_SCORE else None), best.score
