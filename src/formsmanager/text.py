"""Read the words on a page, from its text layer when it has one, otherwise by OCR."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image

from .detect import threads
from .marks import garbled
from .pdf import PageGeometry, Word, clip, digital_words

# Scans sometimes carry a stray digital stamp or page number; that is not a usable text layer.
MIN_DIGITAL_WORDS = 15


@lru_cache(maxsize=1)
def _engine():
    from rapidocr import RapidOCR

    return RapidOCR(
        params={
            "Global.log_level": "error",
            "Global.return_word_box": True,
            "EngineConfig.onnxruntime.intra_op_num_threads": threads() or -1,
        }
    )


def ocr_words(image: Image.Image) -> list[Word]:
    result = _engine()(np.asarray(image.convert("RGB"))[:, :, ::-1])
    words = []
    if not result.txts:  # On an empty page the result holds a placeholder, not a list.
        return words
    for line in result.word_results or []:
        for text, _score, quad in line:
            xs, ys = [p[0] for p in quad], [p[1] for p in quad]
            box = clip(
                (
                    min(xs) / image.width,
                    min(ys) / image.height,
                    max(xs) / image.width,
                    max(ys) / image.height,
                )
            )
            if text.strip() and box:
                words.append(Word(text.strip(), box))
    return words


def read_words(path: str | Path, page: int, geometry: PageGeometry, image: Image.Image):
    words = digital_words(path, page, geometry)
    usable = len(words) >= MIN_DIGITAL_WORDS and not garbled(words)
    return words if usable else ocr_words(image)
