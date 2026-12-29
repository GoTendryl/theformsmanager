"""Find blanks on a page image with FFDetr (Apache-2.0), an RF-DETR model run by ONNX Runtime.

Nothing is downloaded here. The model file must be fetched on purpose; see the README.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image

from .pdf import clip
from .schema import BBox, Kind

MODEL_NAME = "ffdetr-1024.onnx"
MODEL_SHA256 = "4b98b3e25341f64a289034a8f7a42d945c7e528aae23fa912eaa2ba5f610c6e2"
MODEL_REVISION = "c3b9239673fc09710f391b97be575aac85e496e1"
MODEL_URL = f"https://huggingface.co/docspring/ffdetr-onnx/resolve/{MODEL_REVISION}/{MODEL_NAME}"

SIZE = 1024
KINDS: tuple[Kind, ...] = ("text", "checkbox", "signature")
MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


class ModelNotFound(RuntimeError):
    pass


@dataclass(frozen=True)
class Detection:
    kind: Kind
    bbox: BBox
    confidence: float


def threads() -> int:
    """CPU threads per model. Set FORMS_THREADS when running several processes; 0 means automatic."""
    return int(os.environ.get("FORMS_THREADS", "0"))


def model_path() -> Path:
    if override := os.environ.get("FORMS_MODEL"):
        return Path(override)
    return Path.home() / ".cache" / "formsmanager" / MODEL_NAME


@lru_cache(maxsize=1)
def _session(path: Path):
    import onnxruntime

    if not path.is_file():
        raise ModelNotFound(
            f"Detector model not found at {path}.\nDownload it from {MODEL_URL}\n"
            "and put it there, or set FORMS_MODEL to its location."
        )
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != MODEL_SHA256:
        raise ModelNotFound(f"{path} is damaged or is not the expected model (checksum differs).")
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = threads()
    return onnxruntime.InferenceSession(data, options, providers=["CPUExecutionProvider"])


def iou(a: BBox, b: BBox) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    area = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1])
    return w * h / (area - w * h)


def detect(image: Image.Image, confidence: float = 0.3, overlap: float = 0.1) -> list[Detection]:
    small = image.convert("RGB").resize((SIZE, SIZE), Image.Resampling.BILINEAR)
    x = (np.asarray(small, dtype=np.float32) / 255 - MEAN) / STD
    boxes, logits = _session(model_path()).run(
        ["dets", "labels"], {"input": x.transpose(2, 0, 1)[None]}
    )
    scores = 1 / (1 + np.exp(-logits[0][:, : len(KINDS)]))

    found: list[Detection] = []
    for flat in np.argsort(scores, axis=None)[::-1]:
        query, kind = divmod(int(flat), len(KINDS))
        score = float(scores[query, kind])
        if score < confidence:
            break
        cx, cy, w, h = boxes[0][query]
        box = clip((cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2))
        if box and all(iou(box, f.bbox) <= overlap for f in found):
            found.append(Detection(KINDS[kind], box, score))
    return found
