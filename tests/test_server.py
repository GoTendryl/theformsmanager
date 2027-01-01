"""The import app's server and form library, on the made-up form of test_extract."""

import http.client
import json
import shutil
import socket
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from reportlab.pdfgen.canvas import Canvas

from formsmanager import server as app
from formsmanager.fill import fill
from formsmanager.library import Library

from .test_extract import ANSWERS, draw_on, make_blank, make_form

OURS = {"X-Forms-Manager": "1"}


@pytest.fixture(scope="module")
def folders(tmp_path_factory):
    root = tmp_path_factory.mktemp("library")
    (root / "maps").mkdir()
    (root / "blanks").mkdir()
    for name, code, seed in (("demo-form", "XX:DEMO", 1), ("other", "XX:OTHER", 2)):
        blank = make_blank(root / "blanks" / f"{name}.pdf", name=code, seed=seed)
        make_form(blank).save(root / "maps" / f"{name}.schema.json")
    make_form(make_blank(root / "lost.pdf", seed=3)).save(root / "maps" / "lost.schema.json")
    form = make_form(root / "blanks" / "demo-form.pdf")
    fill(root / "blanks" / "demo-form.pdf", form, ANSWERS, root / "done.pdf")
    return root


@pytest.fixture
def running(folders, tmp_path):
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "index.html").write_text("the app")
    (tmp_path / "secret.txt").write_text("not for the browser")
    app._start(folders / "maps", folders / "blanks")
    imports = app.Imports(tmp_path / "data", app._library, ThreadPoolExecutor(1))
    server = app.Server(imports, tmp_path / "web", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def call(method, path, body=None, headers=OURS):
        link = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=60)
        link.request(method, path, body, headers)
        answer = link.getresponse()
        data = answer.read()
        link.close()
        if answer.headers["Content-Type"] == "application/json":
            data = json.loads(data)
        return answer.status, data

    call.imports, call.server = imports, server
    yield call
    server.shutdown()
    server.server_close()
    imports.pool.shutdown()


def finished(call, id):
    for _ in range(600):
        _, item = call("GET", f"/api/imports/{id}")
        if item["status"] not in ("waiting", "reading"):
            return item
        time.sleep(0.1)
    raise AssertionError("still reading")


def test_library_recognises_copies(folders, tmp_path):
    library = Library(folders / "maps", folders / "blanks")
    assert library.titles() == {"demo-form": "Demo form", "other": "Other"}
    assert library.without_blank == ["lost"]
    assert library.identify(folders / "done.pdf") == "demo-form"
    # The footer names the form even if its revision is unknown. Without a code, the words decide.
    newer = make_blank(tmp_path / "newer.pdf", revision="9/31", name="XX:OTHER", seed=7)
    assert library.identify(newer) == "other"
    assert library.identify(make_blank(tmp_path / "bare.pdf", name="Page", seed=2)) in library.forms
    strange = Canvas(str(tmp_path / "strange.pdf"))
    strange.drawString(60, 700, "Nothing like any of the forms")
    strange.save()
    assert library.identify(tmp_path / "strange.pdf") is None


def test_import_read_and_delete(running, folders):
    pdf = (folders / "done.pdf").read_bytes()
    status, item = running("POST", "/api/imports?name=C%3A%5Cdeals%5CMy%20deal.pdf", pdf)
    assert status == 201 and item["name"] == "My deal.pdf"
    item = finished(running, item["id"])
    assert (item["status"], item["title"]) == ("read", "Demo form")
    assert item["counts"] == {
        "read": item["counts"]["read"],
        "check": 2,  # The made-up map joins two blanks that are separate on the page.
        "pages": 2,
        "pages_not_read": 0,
        "missing_pages": 0,
    }
    values = {v["id"]: v["value"] for v in item["result"]["values"]}
    assert values["owner"] == "Ada Lovelace" and values["dated"] == "2027-03-05"

    path = f"/api/imports/{item['id']}"
    for value in item["result"]["values"]:
        assert value.pop("suggestions") == []  # For the app only.
    assert running("GET", f"{path}/values.json")[1] == item["result"]
    assert running("GET", f"{path}/pages/2")[1].startswith(b"\xff\xd8\xff")
    assert [running("GET", f"{path}/pages/{n}")[0] for n in ("0", "3", "x")] == [404] * 3
    assert "result" not in running("GET", "/api/imports")[1][0]

    folder = running.imports.folder / item["id"]
    assert folder.is_dir() and running("DELETE", path)[0] == 200
    assert not folder.exists() and running("GET", path)[0] == 404


def test_the_user_can_choose_the_form(running, folders, tmp_path):
    odd = draw_on(folders / "done.pdf", tmp_path / "odd.pdf", lambda c: None)
    _, item = running("POST", "/api/imports?name=odd.pdf", odd.read_bytes())
    path = f"/api/imports/{item['id']}/form"
    assert finished(running, item["id"])["form"] == "demo-form"
    assert running("POST", path, b'{"form": "../lost"}')[0] == 400
    assert running("POST", path, b"[]")[0] == 400
    assert running("POST", path, b'{"form": "other"}')[0] == 200
    assert finished(running, item["id"])["status"] == "choose_form"  # No page of it matches.
    running("POST", path, b'{"form": "demo-form"}')
    assert finished(running, item["id"])["status"] == "read"


def test_bad_files(running, monkeypatch):
    assert running("POST", "/api/imports?name=a.txt", b"hello")[0] == 415
    monkeypatch.setattr(app, "MOST_BYTES", 5_000_000)
    assert running("POST", "/api/imports?name=big.pdf", bytes(20_000_000))[0] == 413
    _, item = running("POST", "/api/imports?name=broken.pdf", b"%PDF-1.7 and then nothing")
    item = finished(running, item["id"])
    assert (item["status"], item["error"]) == ("failed", "not_a_readable_pdf")
    assert running("GET", f"/api/imports/{item['id']}/pages/1")[0] == 404


def test_other_web_sites_are_kept_out(running, folders):
    pdf = (folders / "done.pdf").read_bytes()
    assert running("POST", "/api/imports?name=a.pdf", pdf, {})[0] == 403
    assert running("GET", "/api/imports", None, {"Host": "evil.example"})[0] == 403
    assert running("GET", "/api/imports")[1] == []
    assert running("GET", "/") == (200, b"the app")
    for path in ("/../secret.txt", "/%2e%2e/secret.txt", "/..%5csecret.txt", "/C:/Windows/win.ini"):
        assert running("GET", path)[0] == 404


def test_restart(running, folders):
    pdf = (folders / "done.pdf").read_bytes()
    done = running("POST", "/api/imports?name=done.pdf", pdf)[1]["id"]
    finished(running, done)
    folder = running.imports.folder
    # One was being read when the program stopped, and one was being deleted.
    half, gone = folder / ("a" * 32), folder / ("b" * 32)
    shutil.copytree(folder / done, half)
    note = json.loads((half / "import.json").read_text("utf-8"))
    (half / "import.json").write_text(json.dumps(note | {"id": "a" * 32, "status": "reading"}))
    gone.mkdir()
    (gone / "copy.pdf").write_bytes(pdf)
    with ThreadPoolExecutor(1) as pool:
        again = app.Imports(folder, app._library, pool)
    assert {i["id"]: i["status"] for i in again.all()} == {done: "read", "a" * 32: "read"}
    assert not gone.exists()


def test_only_one_other_address_may_use_it(running):
    """That is where "flutter run" serves the app. Without it, none may."""

    def ask(method, origin):
        link = http.client.HTTPConnection("127.0.0.1", running.server.server_port, timeout=60)
        link.request(method, "/api/imports", headers={"Origin": origin})
        answer = link.getresponse()
        answer.read()
        link.close()
        return answer.status, answer.headers["Access-Control-Allow-Origin"]

    ours, other = "http://localhost:8766", "http://localhost:8767"
    assert ask("GET", ours) == (200, None)  # The browser keeps this from the page.
    assert ask("OPTIONS", ours) == (403, None)
    running.server.also_from = ours
    assert ask("GET", ours) == ask("OPTIONS", ours) == (200, ours)
    assert ask("GET", other) == (200, None)
    assert ask("OPTIONS", other) == (403, None)


def test_reads_and_stops_when_started_by_flutter_run(folders, tmp_path):
    """Started as tool/flutter_run.py does it, with a real process that reads the forms."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    command = [sys.executable, "-c", "from formsmanager.cli import app; app()", "serve"]
    command += [str(folders / "maps"), str(folders / "blanks"), "--data", str(tmp_path / "data")]
    command += ["--port", str(port), "--flutter-run", "http://localhost:8766"]
    server = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)

    def call(method, path, body=None):
        link = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
        link.request(method, path, body, OURS)
        answer = link.getresponse()
        data = json.loads(answer.read())
        link.close()
        return answer.status, data

    try:
        for _ in range(240):
            try:
                call("GET", "/api/forms")
                break
            except OSError:
                time.sleep(0.25)
        _, item = call("POST", "/api/imports?name=a.pdf", (folders / "done.pdf").read_bytes())
        assert finished(call, item["id"])["status"] == "read"
        server.stdin.close()
        assert server.wait(30) == 0
    finally:
        server.kill()
