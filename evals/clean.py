"""Delete generated files: evals/out and the Python, pytest and ruff caches.

Forms, the detector model and .venv are never touched.
"""

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main():
    targets = [ROOT / "evals" / "out", ROOT / ".pytest_cache", ROOT / ".ruff_cache"]
    for folder in ("src", "tests", "evals"):
        targets += (ROOT / folder).rglob("__pycache__")
    for target in targets:
        if target.is_dir():
            shutil.rmtree(target)
            print(f"Removed {target.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
