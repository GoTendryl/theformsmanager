"""The app's back end: takes completed copies, reads them one by one, and keeps the results.

It listens on this computer only. Everything stays in one folder, and nothing is sent anywhere.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
import threading
import uuid
from concurrent.futures import Executor, Future, ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from datetime import UTC, datetime
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

from .client import Client
from .library import Library
from .pdf import geometries, render
from .review import BadReview, decide, left_to_check, reviewed, suggestions

MOST_BYTES = 100 * 1024 * 1024
PAGE_DPI = 200  # Enough to tell a comma from a full stop when enlarged.
TYPES = {
    ".css": "text/css",
    ".html": "text/html; charset=utf-8",
    ".ico": "image/x-icon",
    ".js": "text/javascript",
    ".json": "application/json",
    ".mjs": "text/javascript",
    ".otf": "font/otf",
    ".png": "image/png",
    ".ttf": "font/ttf",
    ".wasm": "application/wasm",
}
# The browser itself then refuses to load anything from, or send anything to, another address.
POLICY = (
    "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' blob: data:; font-src 'self' data:; connect-src 'self'; worker-src 'self' "
    "blob:; frame-ancestors 'none'; form-action 'none'; base-uri 'self'"
)
WAITING, READING, READ, CHOOSE, FAILED = "waiting", "reading", "read", "choose_form", "failed"
RECORD = "client-record.json"
_library: Library | None = None
_drawing = threading.Lock()  # The PDF library cannot draw two pages at once.


def _start(schemas: Path, blanks: Path) -> None:
    global _library
    _library = Library(schemas, blanks)


def _warm_up() -> None:
    _library._print  # noqa: B018 - reads every blank form once, before the first copy arrives.


def read_copy(pdf: Path, form: str | None) -> tuple[str | None, dict | None, str | None]:
    """The form, what was read, and what went wrong. Runs in a process of its own."""
    from .extract import extract
    from .schema import Form

    try:
        geometries(pdf)
    except Exception:  # noqa: BLE001 - damaged files fail in many ways.
        return form, None, "not_a_readable_pdf"
    try:
        name = form or _library.identify(pdf)
        if name is None:
            return None, None, None
        schema, blank = _library.forms[name]
        return name, extract(pdf, blank, Form.load(schema)), None
    except Exception as e:  # noqa: BLE001 - one bad file must not stop the others.
        # The message could quote the document, so only the kind of error is kept.
        return form, None, f"reader_error: {type(e).__name__}"


class Imports:
    def __init__(
        self,
        folder: Path,
        library: Library,
        pool: Executor | None = None,
        start=(),
        client: Client | None = None,
    ):
        self.folder, self.library, self.start, self.client = folder, library, start, client
        self.lock = threading.RLock()
        self.items: dict[str, dict] = {}
        folder.mkdir(parents=True, exist_ok=True)
        self.pool = pool or self._new_pool()
        for place in sorted(folder.iterdir()):
            if not re.fullmatch(r"[0-9a-f]{32}", place.name):
                continue
            try:
                item = json.loads((place / "import.json").read_text("utf-8"))
            except (OSError, ValueError):
                shutil.rmtree(place, ignore_errors=True)  # Left over from an unfinished delete.
                continue
            item.setdefault("approved", None)
            self.items[place.name] = item
            if item["status"] in (WAITING, READING):
                self._queue(item["id"], item["form"])

    def _new_pool(self) -> Executor:
        pool = ProcessPoolExecutor(1, initializer=_start, initargs=self.start)
        pool.submit(_warm_up)
        return pool

    def _save(self, item: dict) -> None:
        path = self.folder / item["id"] / "import.json"
        part = path.with_suffix(".part")
        part.write_text(json.dumps(item, ensure_ascii=False), "utf-8")
        part.replace(path)

    def add(self, name: str, data: bytes) -> dict:
        item = {
            "id": uuid.uuid4().hex,
            "name": name,
            "added": datetime.now(UTC).isoformat(timespec="microseconds"),
            "status": WAITING,
            "form": None,
            "error": None,
            "counts": None,
            "approved": None,
        }
        place = self.folder / item["id"]
        place.mkdir()
        (place / "copy.pdf").write_bytes(data)
        with self.lock:
            self._save(item)
            self.items[item["id"]] = item
            self._queue(item["id"], None)
        return self.public(item)

    def _queue(self, id: str, form: str | None) -> None:
        item = self.items[id]
        item |= {"status": WAITING, "form": form, "error": None, "counts": None, "approved": None}
        for about_another_reading in ("review.json", RECORD):
            (self.folder / id / about_another_reading).unlink(missing_ok=True)
        self._save(item)
        args = read_copy, self.folder / id / "copy.pdf", form
        try:
            job = self.pool.submit(*args)
        except BrokenProcessPool:
            self.pool = self._new_pool()
            job = self.pool.submit(*args)
        item["status"] = READING
        job.add_done_callback(lambda done: self._finish(id, done))

    def _finish(self, id: str, job: Future) -> None:
        try:
            form, result, error = job.result()
        except Exception as e:  # noqa: BLE001 - the process itself may have died.
            form, result, error = None, None, f"reader_error: {type(e).__name__}"
        with self.lock:
            item = self.items.get(id)
            if item is None:
                shutil.rmtree(self.folder / id, ignore_errors=True)  # Deleted while being read.
                return
            item |= {"form": form, "error": error}
            if error:
                item["status"] = FAILED
            elif result is None or not result["form"]["recognised"]:
                item["status"] = CHOOSE
            else:
                (self.folder / id / "values.json").write_text(
                    json.dumps(result, indent=2, ensure_ascii=False) + "\n", "utf-8"
                )
                item |= {"status": READ, "counts": counts(result)}
            self._save(item)

    def public(self, item: dict) -> dict:
        form = item["form"]
        return item | {"title": self.library.titles().get(form) if form else None}

    def all(self) -> list[dict]:
        with self.lock:
            items = sorted(self.items.values(), key=lambda i: i["added"], reverse=True)
            return [self.public(i) for i in items]

    def one(self, id: str) -> dict | None:
        with self.lock:
            item = self.items.get(id)
            if item is None:
                return None
            out = self.public(item)
            if item["status"] == READ:
                out["has_mapping"] = bool(self.client) and item["form"] in self.client.forms()
                out["result"] = result = self.values(id)
                for value in result["values"]:
                    value["suggestions"] = suggestions(value) if not value["review"] else []
        return out

    def _was_read(self, id: str) -> dict:
        return json.loads((self.folder / id / "values.json").read_text("utf-8"))

    def _reviews(self, id: str) -> dict[str, dict]:
        try:
            return json.loads((self.folder / id / "review.json").read_text("utf-8"))
        except FileNotFoundError:
            return {}

    def values(self, id: str) -> dict:
        """What was read, with every correction applied."""
        return {"approved": self.items[id]["approved"]} | reviewed(
            self._was_read(id), self._reviews(id)
        )

    def review(self, id: str, form: str, value: str, action: str, answer=None) -> None:
        with self.lock:
            item = self.items[id]
            # The numbers of blanks mean something else on another form.
            if item["status"] != READ or item["form"] != form:
                raise BadReview("reading_changed")
            if item["approved"]:
                raise BadReview("already_approved")
            reviews = self._reviews(id)
            if action == "undo":
                reviews.pop(value, None)
            else:
                reviews[value] = decide(self._was_read(id), value, action, answer)
            path = self.folder / id / "review.json"
            part = path.with_suffix(".part")
            part.write_text(json.dumps(reviews, ensure_ascii=False), "utf-8")
            part.replace(path)
            item["counts"] = counts(self.values(id))
            self._save(item)

    def approve(self, id: str, form: str, approved: bool) -> None:
        with self.lock:
            item = self.items[id]
            if item["status"] != READ or item["form"] != form:
                raise BadReview("reading_changed")
            if approved and item["counts"]["check"]:
                raise BadReview("not_all_checked")
            item["approved"] = datetime.now(UTC).isoformat(timespec="seconds") if approved else None
            (self.folder / id / RECORD).unlink(missing_ok=True)  # It may no longer be right.
            self._save(item)

    def record(self, id: str, form: str, answers: dict[str, str]) -> dict:
        """The client's record of an approved form, and what is wrong with it."""
        with self.lock:
            item = self.items[id]
            if item["status"] != READ or item["form"] != form:
                raise BadReview("reading_changed")
            if not item["approved"]:
                raise BadReview("not_approved")
            if self.client is None or form not in self.client.forms():
                raise BadReview("no_mapping")
            return self.client.record(form, self.values(id), answers)

    def save_record(self, id: str, form: str, answers: dict[str, str], digest: str) -> dict:
        """Keep the record in a file here, if it is still the very one the user was shown."""
        with self.lock:
            record = self.record(id, form, answers)
            if record["errors"]:
                raise BadReview("record_has_errors")
            if record["digest"] != digest:
                raise BadReview("record_changed")
            path = self.folder / id / RECORD
            part = path.with_suffix(".part")
            part.write_bytes(record["text"].encode())
            part.replace(path)
            return record

    def saved_record(self, id: str) -> bytes | None:
        with self.lock:
            try:
                return (self.folder / id / RECORD).read_bytes() if id in self.items else None
            except FileNotFoundError:
                return None

    def reread(self, id: str, form: str) -> dict | None:
        """Read again as a form the user chose. None if it is still being read."""
        with self.lock:
            item = self.items[id]
            if item["status"] in (WAITING, READING):
                return None
            self._queue(id, form)
            return self.public(item)

    def delete(self, id: str) -> None:
        with self.lock:
            item = self.items.pop(id)
            place = self.folder / id
            (place / "import.json").unlink(missing_ok=True)  # Then a restart finishes the job.
            if item["status"] not in (WAITING, READING):
                shutil.rmtree(place, ignore_errors=True)
        self.page.cache_clear()

    @lru_cache(maxsize=24)  # noqa: B019 - there is one of these, and it lasts as long as the program.
    def page(self, id: str, number: int) -> bytes | None:
        path = self.folder / id / "copy.pdf"
        with _drawing:
            if not 0 <= number < len(geometries(path)):
                return None
            image = render(path, number, PAGE_DPI)
        out = BytesIO()
        image.convert("RGB").save(out, "JPEG", quality=92)
        return out.getvalue()


def counts(result: dict) -> dict:
    values = result["values"]
    return {
        "read": sum(v["status"] not in ("empty", "page_missing") for v in values),
        "check": left_to_check(result),
        "pages": len(result["pages"]),
        "pages_not_read": sum(s["status"] != "read" for s in result["pages"]),
        "missing_pages": len(result["missing_pages"]),
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "FormsManager"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    server: Server

    def log_message(self, *_):
        pass  # Addresses hold file names, which may be private.

    def _send(self, code: int, body: bytes, kind: str, **more: str) -> None:
        self.send_response(code)
        headers = {
            "Content-Type": kind,
            "Content-Length": str(len(body)),
            "Cache-Control": "no-store" if self.path.startswith("/api/") else "no-cache",
            "Content-Security-Policy": POLICY,
            "Cross-Origin-Resource-Policy": "same-origin",
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
        } | {k.replace("_", "-"): v for k, v in more.items()}
        if self._from_flutter_run():
            headers |= {"Access-Control-Allow-Origin": self.server.also_from, "Vary": "Origin"}
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _from_flutter_run(self) -> bool:
        return self.headers.get("Origin") == self.server.also_from is not None

    def _json(self, data, code: int = 200) -> None:
        self._send(code, json.dumps(data, ensure_ascii=False).encode(), "application/json")

    def _refuse(self, code: int, reason: str) -> None:
        # Windows drops the answer if the connection closes with part of the request unread.
        left = 0 if self.unread is None else min(self.unread, 10 * MOST_BYTES)
        while left > 0 and (part := self.rfile.read(min(left, 1 << 20))):
            left -= len(part)
        self.close_connection = True
        self._json({"error": reason}, code)

    def _allowed(self, changes: bool) -> bool:
        """Other web sites open in the same browser must not reach the documents here."""
        port = self.server.server_port
        if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            self._refuse(403, "wrong_address")
            return False
        # A page from elsewhere cannot send this header without a permission that only the app gets,
        # when "flutter run" serves it.
        if changes and self.headers.get("X-Forms-Manager") != "1":
            self._refuse(403, "not_from_the_app")
            return False
        return True

    def parse_request(self) -> bool:
        ok = super().parse_request()
        length = self.headers.get("Content-Length", "") if ok else ""
        self.unread = int(length) if length.isdecimal() else None
        return ok

    def _body(self, most: int) -> bytes | None:
        if self.unread is None:
            self._refuse(411, "length_missing")
        elif self.unread > most:
            self._refuse(413, "too_large")
        else:
            size, self.unread = self.unread, 0
            return self.rfile.read(size)
        return None

    def _object(self) -> dict | None:
        if (data := self._body(100_000)) is None:
            return None
        try:
            data = json.loads(data)
        except ValueError:
            data = None
        if not isinstance(data, dict):
            self._refuse(400, "not_an_object")
            return None
        return data

    def _route(self) -> tuple[list[str], dict]:
        url = urlsplit(self.path)
        return [unquote(p) for p in url.path.split("/") if p], parse_qs(url.query)

    def do_OPTIONS(self) -> None:
        """A browser asks this first if the app comes from another address."""
        if not self._allowed(changes=False):
            return
        if not self._from_flutter_run():
            self._refuse(403, "not_from_the_app")
            return
        self._send(
            200,
            b"",
            "text/plain",
            Access_Control_Allow_Methods="GET, POST, DELETE",
            Access_Control_Allow_Headers="X-Forms-Manager, Content-Type",
        )

    def do_GET(self) -> None:
        if not self._allowed(changes=False):
            return
        parts, _ = self._route()
        imports = self.server.imports
        match parts:
            case ["api", "forms"]:
                titles = self.server.imports.library.titles()
                self._json([{"name": n, "title": t} for n, t in titles.items()])
            case ["api", "imports"]:
                self._json(imports.all())
            case ["api", "imports", id] if item := imports.one(id):
                self._json(item)
            case ["api", "imports", id, "values.json"] if (item := imports.one(id)) and (
                item["status"] == READ
            ):
                ending = ".values.json" if item["approved"] else ".draft.values.json"
                name = quote(Path(item["name"]).stem + ending, safe="")
                self._send(
                    200,
                    (json.dumps(imports.values(id), indent=2, ensure_ascii=False) + "\n").encode(),
                    "application/json",
                    Content_Disposition=f"attachment; filename*=UTF-8''{name}",
                )
            case ["api", "imports", id, "client-record.json"] if (item := imports.one(id)) and (
                data := imports.saved_record(id)
            ):
                name = quote(f"{Path(item['name']).stem}.{RECORD}", safe="")
                self._send(
                    200,
                    data,
                    "application/json",
                    Content_Disposition=f"attachment; filename*=UTF-8''{name}",
                )
            case ["api", "imports", id, "pages", number] if (
                imports.one(id) and number.isdecimal()
            ) and (image := self._picture(id, int(number) - 1)):
                self._send(200, image, "image/jpeg")
            case ["api", *_]:
                self._refuse(404, "not_found")
            case _:
                self._file(parts)

    def _picture(self, id: str, number: int) -> bytes | None:
        try:
            return self.server.imports.page(id, number)
        except Exception:  # noqa: BLE001 - a damaged PDF.
            return None

    def _file(self, parts: list[str]) -> None:
        root = self.server.app.resolve()
        path = root.joinpath(*parts or ["index.html"]).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            self._refuse(404, "not_found")
            return
        self._send(200, path.read_bytes(), TYPES.get(path.suffix, "application/octet-stream"))

    def do_POST(self) -> None:
        if not self._allowed(changes=True):
            return
        parts, query = self._route()
        imports = self.server.imports
        match parts:
            case ["api", "imports"]:
                if (data := self._body(MOST_BYTES)) is None:
                    return
                if b"%PDF-" not in data[:1024]:
                    self._refuse(415, "not_a_pdf")
                    return
                name = re.split(r"[\\/]", query.get("name", [""])[0])[-1].strip()[:200]
                self._json(imports.add(name or "Untitled.pdf", data), 201)
            case ["api", "imports", id, "review" | "approval" as what] if imports.one(id):
                if (data := self._object()) is None:
                    return
                form = data.get("form")
                try:
                    if what == "approval":
                        imports.approve(id, form, data.get("approved") is True)
                    else:
                        value, action = str(data.get("value")), data.get("action")
                        imports.review(id, form, value, action, data.get("answer"))
                except BadReview as e:
                    self._refuse(409, str(e))
                    return
                self._json(imports.one(id))
            case ["api", "imports", id, "record"] if imports.one(id):
                if (data := self._object()) is None:
                    return
                answers, digest = data.get("answers"), data.get("save")
                if not isinstance(answers, dict) or not all(
                    isinstance(a, str) for a in answers.values()
                ):
                    self._refuse(400, "wrong_answers")
                    return
                try:
                    if digest is None:
                        self._json(imports.record(id, data.get("form"), answers))
                    else:
                        self._json(imports.save_record(id, data.get("form"), answers, digest))
                except BadReview as e:
                    self._refuse(409, str(e))
            case ["api", "imports", id, "form"] if imports.one(id):
                if (data := self._object()) is None:
                    return
                form = data.get("form")
                if not isinstance(form, str) or form not in imports.library.forms:
                    self._refuse(400, "unknown_form")
                elif item := imports.reread(id, form):
                    self._json(item)
                else:
                    self._refuse(409, "still_reading")
            case _:
                self._refuse(404, "not_found")

    def do_DELETE(self) -> None:
        if not self._allowed(changes=True):
            return
        match self._route()[0]:
            case ["api", "imports", id] if self.server.imports.one(id):
                self.server.imports.delete(id)
                self._json({})
            case _:
                self._refuse(404, "not_found")


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False  # On Windows, two copies could otherwise share one port.

    def __init__(self, imports: Imports, app: Path, port: int, also_from: str | None = None):
        """`also_from` is the one other address whose pages may use this, such as "flutter run"."""
        super().__init__(("127.0.0.1", port), Handler)
        self.imports, self.app, self.also_from = imports, app, also_from

    def handle_error(self, request, client_address) -> None:
        if not isinstance(sys.exception(), ConnectionError):  # A closed browser is no error.
            super().handle_error(request, client_address)
