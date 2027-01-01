"""Makes "flutter run" start both halves of the import app: what reads the forms, and the screens.

tool/flutter and tool/flutter.bat stand in front of the real Flutter in this project's VS Code
terminals, and hand "flutter run" to this file. What "forms serve" is given is in work/serve.txt, one
argument a line, as the names of the folders may be private.
"""

import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "app"
SETTINGS = ROOT / "work" / "serve.txt"
SERVER_PORT, APP_PORT = 8765, 8766
# As strict as Flutter's own tools for changing a running app allow. Nothing from the internet.
LOCAL = "http://localhost:* ws://localhost:* http://127.0.0.1:* ws://127.0.0.1:*"
POLICY = (
    f"default-src 'self' blob: data: {LOCAL}; "
    f"script-src 'self' 'unsafe-inline' 'unsafe-eval' blob: {LOCAL}; "
    "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; form-action 'none'"
)


def real_flutter() -> str:
    ours = Path(__file__).resolve().parent
    places = [p for p in os.environ["PATH"].split(os.pathsep) if p and Path(p).resolve() != ours]
    return shutil.which("flutter", path=os.pathsep.join(places)) or sys.exit("Flutter is not here.")


def has(args: list[str], *names: str) -> bool:
    return any(a.split("=")[0] in names for a in args)


def flutter_arguments(args: list[str]) -> list[str]:
    """What was typed, and whatever it leaves open."""
    out = [*args, f"--dart-define=SERVER=http://127.0.0.1:{SERVER_PORT}"]
    out += ["--web-hostname=localhost", f"--web-port={APP_PORT}"]
    out += [f"--web-header=Content-Security-Policy={POLICY}"]
    if not has(args, "--device-id") and not any(re.match("-d($|[^-])", a) for a in args):
        out += ["-d", "chrome"]
    if not has(args, "--web-resources-cdn", "--no-web-resources-cdn"):
        out.append("--no-web-resources-cdn")
    # The browser that Flutter opens is only for this, so it need not fetch parts of its own.
    return out + [
        "--web-browser-flag=--disable-component-update",
        "--web-browser-flag=--disable-background-networking",
    ]


def in_use(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def start_server() -> subprocess.Popen:
    if not SETTINGS.is_file():
        sys.exit(f"{SETTINGS} is missing. Put what follows “forms serve” in it, one thing a line.")
    given = [line.strip() for line in SETTINGS.read_text("utf-8").splitlines() if line.strip()]
    command = [sys.executable, "-c", "from formsmanager.cli import app; app()", "serve", *given]
    command += ["--port", str(SERVER_PORT), "--flutter-run", f"http://localhost:{APP_PORT}"]
    # In a group of its own, Ctrl+C does not reach it. It stops when its input is closed, which
    # also happens if this window is.
    group = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    return subprocess.Popen(command, cwd=ROOT, stdin=subprocess.PIPE, creationflags=group)


def wait_for(server: subprocess.Popen) -> None:
    for _ in range(240):
        if server.poll() is not None:
            sys.exit("The part that reads the forms could not start.")
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{SERVER_PORT}/api/forms", timeout=5):
                return
        except OSError:
            time.sleep(0.25)
    sys.exit("The part that reads the forms did not answer.")


def main(args: list[str]) -> int:
    here = Path.cwd()
    other = here != APP and (here / "pubspec.yaml").is_file()
    if other or has(args, "-h", "--help", "--web-port", "--web-hostname"):
        return subprocess.call([real_flutter(), *args])
    flutter = real_flutter()
    for port in (SERVER_PORT, APP_PORT):
        if in_use(port):
            sys.exit(f"Port {port} is in use. Is the app already running? Stop that one first.")
    print("Starting the part that reads the forms ...", flush=True)
    server = start_server()
    try:
        wait_for(server)
        screens = subprocess.Popen([flutter, *flutter_arguments(args)], cwd=APP)
        while True:
            try:
                return screens.wait()
            except KeyboardInterrupt:
                pass  # Flutter got it too, and is stopping.
    finally:
        server.stdin.close()
        try:
            server.wait(10)
        except subprocess.TimeoutExpired:
            server.kill()
        print("The part that reads the forms has stopped.")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
