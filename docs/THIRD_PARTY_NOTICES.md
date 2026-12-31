# Third-party software

The Forms Manager uses the packages below but does not include their code. Exact versions are in
[windows-py313.lock](../requirements/windows-py313.lock). Licenses are as declared on PyPI in December 2026.

| License | Packages |
|---|---|
| MIT | onnxruntime, pydantic, pydantic-core, typer, rich, markdown-it-py, mdurl, annotated-doc, annotated-types, typing-inspection, charset-normalizer, colorlog, pyclipper, PyYAML, six, urllib3 |
| MIT-CMU | Pillow |
| BSD | numpy (and others), pypdf, reportlab, shapely, omegaconf, protobuf, idna, Pygments, colorama |
| Apache-2.0 | rapidocr, opencv-python-headless, flatbuffers, requests |
| BSD-3-Clause / Apache-2.0 | pypdfium2 |
| Apache-2.0 / BSD-2-Clause | packaging |
| ISC | shellingham |
| PSF-2.0 | typing-extensions |
| MPL-2.0 | certifi, tqdm (also MIT) |

Development only: pytest, pluggy, iniconfig, ruff, setuptools (all MIT).

**Models**

- FFDetr form field detector by Joe Barrow, converted to ONNX by DocSpring. Apache-2.0.
  <https://huggingface.co/docspring/ffdetr-onnx>
- PP-OCR text models by PaddlePaddle, included in the rapidocr package. Apache-2.0.

**Import app**

- The Roboto fonts in `app/fonts` are included in this repository. Copyright Google. Apache-2.0, see
  [roboto_license.txt](../app/fonts/roboto_license.txt).
- Built with Flutter and the Dart packages http and web (all BSD-3-Clause). A built app also contains
  their code and the Skia drawing engine. Its `assets/NOTICES` file lists every license.

**Test forms**

- The PDFs in `evals/forms/public` are blank forms published by the US Internal Revenue Service.

**Before distributing a bundled product**, review the notices inside the OpenCV and PDFium builds,
which contain further third-party libraries under their own licenses.
