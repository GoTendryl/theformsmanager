"""Command line: detect, questions, ask, fill, extract, serve."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Annotated

import typer
from pydantic import ValidationError

from .answers import AnswerError, load_answers, missing_required, questions
from .schema import Form

app = typer.Typer(
    help="Turn flat PDF forms into questions, then fill in the answers or read them back.",
    no_args_is_help=True,
    # Tracebacks with local variables could print private answers.
    pretty_exceptions_enable=False,
)
Input = Annotated[Path, typer.Argument(exists=True, dir_okay=False)]


def _stop(message: str) -> typer.Exit:
    typer.echo(message, err=True)
    return typer.Exit(1)


def _load(path: Path) -> Form:
    try:
        return Form.load(path)
    except ValidationError as e:
        lines = [f"  {'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()]
        raise _stop(f"{path} is not a valid form schema:\n" + "\n".join(lines)) from None


@app.command()
def detect(
    pdf: Input,
    output: Annotated[Path | None, typer.Option("-o", "--output")] = None,
    preview: Annotated[
        Path | None, typer.Option(help="Also write a PDF with numbered blanks")
    ] = None,
    confidence: Annotated[float, typer.Option(min=0.05, max=0.95)] = 0.3,
    ignore_native: Annotated[
        bool, typer.Option(help="Look for blanks even if the PDF is already fillable")
    ] = False,
):
    """Find the blanks in a form and what they ask."""
    from .analyze import analyze
    from .detect import ModelNotFound
    from .preview import preview as write_preview

    try:
        form = analyze(pdf, confidence, ignore_native)
    except ModelNotFound as e:
        raise _stop(str(e)) from None
    output = output or pdf.with_suffix(".schema.json")
    form.save(output)
    typer.echo(f"{len(form.fields)} blanks, {len(form.groups)} groups: {output}")
    unsure = [f.id for f in form.fields if f.label_confidence < 0.5 or f.confidence < 0.5]
    if unsure:
        typer.echo(f"Check these first: {', '.join(unsure)}")
    if preview:
        write_preview(pdf, form, preview)
        typer.echo(f"Preview: {preview}")


@app.command("questions")
def show_questions(schema: Input):
    """Print the questions as JSON, for another program to ask."""
    typer.echo(json.dumps(questions(_load(schema)), indent=2))


@app.command()
def ask(schema: Input, output: Annotated[Path, typer.Option("-o", "--output")]):
    """Ask each question here. Stop at any time; run again to continue."""
    form = _load(schema)
    answers = load_answers(output) if output.exists() else {}
    typer.echo("Press Enter to skip a question, or Ctrl+C to stop. Answers are saved as you go.")
    for q in questions(form):
        if q["id"] in answers:
            continue
        note = "  (label uncertain, check the preview)" if q["label_confidence"] < 0.5 else ""
        typer.echo(f"\n[{q['id']}, page {q['page']}] {q['label'] or '(no label found)'}{note}")
        answers[q["id"]] = _prompt(q)
        output.write_text(json.dumps(answers, indent=2, ensure_ascii=False) + "\n", "utf-8")
    typer.echo(f"\nSaved: {output}")


def _prompt(q: dict):
    options = q["options"]
    for n, option in enumerate(options, 1):
        typer.echo(f"  {n}. {option['label'] or option['id']}")
    many = q["type"] == "choose_any"
    hint = {"yes_no": "y/n", "choose_any": "numbers, separated by commas"}.get(
        q["type"], "number" if options else q["type"]
    )
    while True:
        reply = typer.prompt(hint, default="", show_default=False).strip()
        if not reply:
            return None
        if q["type"] == "yes_no":
            if reply.lower() in ("y", "yes", "n", "no"):
                return reply.lower().startswith("y")
        elif options:
            picks = [p.strip() for p in reply.split(",")] if many else [reply]
            if all(p.isdigit() and 1 <= int(p) <= len(options) for p in picks):
                chosen = [options[int(p) - 1]["id"] for p in picks]
                return chosen if many else chosen[0]
        else:
            return reply
        typer.echo("Please answer using the choices shown.")


@app.command()
def fill(
    pdf: Input,
    schema: Input,
    answers: Input,
    output: Annotated[Path, typer.Option("-o", "--output")],
    font: Annotated[Path | None, typer.Option(help="TrueType font for other alphabets")] = None,
):
    """Write the answers onto the form."""
    from .fill import WrongForm
    from .fill import fill as fill_pdf

    form = _load(schema)
    try:
        values = load_answers(answers)
        fill_pdf(pdf, form, values, output, font)
        missing = missing_required(form, values)
    except (AnswerError, WrongForm) as e:
        raise _stop(f"Nothing was written:\n{e}") from None
    typer.echo(f"Filled: {output}")
    if missing:
        typer.echo(f"Required but not answered: {', '.join(missing)}")
    if by_hand := [f.id for f in form.fields if f.kind == "signature"]:
        typer.echo(f"Sign by hand: {', '.join(by_hand)}")


@app.command()
def extract(
    completed: Input,
    blank: Input,
    schema: Input,
    output: Annotated[Path | None, typer.Option("-o", "--output")] = None,
):
    """Read the typed values back out of a completed copy of BLANK."""
    from .extract import extract as read_values
    from .fill import WrongForm

    try:
        result = read_values(completed, blank, _load(schema))
    except WrongForm as e:
        raise _stop(str(e)) from None
    output = output or completed.with_suffix(".values.json")
    output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", "utf-8")

    # Names and counts only: the values themselves may be private.
    values = result["values"]
    count = {s: sum(v["status"] == s for v in values) for s in ("read", "empty")}
    typer.echo(f"{count['read']} values read, {count['empty']} left empty: {output}")
    for sheet in result["pages"]:
        if sheet["status"] != "read" or sheet["problems"]:
            notes = ", ".join([*sheet["problems"]] or [sheet["status"]])
            typer.echo(f"Page {sheet['page']}: {notes}")
    if result["form"]["problems"]:
        typer.echo(f"Form: {', '.join(result['form']['problems'])}")
    if result["missing_pages"]:
        typer.echo(f"Missing form pages: {', '.join(map(str, result['missing_pages']))}")
    check = [v for v in values if v["problems"] and v["status"] != "page_missing"]
    if check:
        typer.echo("Check these by eye:")
        for v in check:
            typer.echo(f"  {v['key'] or v['id']}, page {v['page']}: {', '.join(v['problems'])}")
    if not result["form"]["recognised"]:
        raise _stop("No page matches this form.")


@app.command()
def serve(
    schemas: Annotated[Path, typer.Argument(exists=True, file_okay=False)],
    blanks: Annotated[Path, typer.Argument(exists=True, file_okay=False)],
    data: Annotated[
        Path, typer.Option(help="Folder for the imported copies and what was read; keep it private")
    ] = Path("work/imports"),
    port: Annotated[int, typer.Option(min=1024, max=65535)] = 8765,
    app_folder: Annotated[Path, typer.Option("--app", help="The built app")] = Path(
        "app/build/web"
    ),
    client_folder: Annotated[
        Path | None,
        typer.Option(
            "--client",
            exists=True,
            file_okay=False,
            help="Folder with a client's columns.json and mappings, to make records for that client",
        ),
    ] = None,
    browser: Annotated[bool, typer.Option(help="Open the app when ready")] = True,
    flutter_run: Annotated[
        str | None,
        typer.Option(
            hidden=True,
            help="Used by tool/flutter_run.py: where Flutter serves the app. Stops with its input.",
        ),
    ] = None,
):
    """Run the import app on this computer, for the maps in SCHEMAS of the forms in BLANKS."""
    import threading
    import webbrowser

    from .client import BadMapping, Client
    from .library import Library
    from .server import Imports, Server

    if not flutter_run and not (app_folder / "index.html").is_file():
        raise _stop(f"The app is not in {app_folder}. Build it first: see app/README.md.")
    library = Library(schemas, blanks)
    if not library.forms:
        raise _stop("No map matches a blank form in those folders.")
    if library.without_blank:
        typer.echo(f"{len(library.without_blank)} maps left out: their blank form is not there.")
    client = Client(client_folder, library) if client_folder else None
    for form in client.forms() if client else ():
        try:
            client.load(form)
            typer.echo(f"Client mapping for {form}: ready.")
        except BadMapping as e:
            typer.echo(f"Client mapping for {form} needs fixing:", err=True)
            typer.echo("\n".join(f"  {p}" for p in e.problems), err=True)
    try:
        server = Server(None, app_folder, port, flutter_run)
    except OSError:
        raise _stop(f"Port {port} is in use. Is the app already running? Try --port.") from None
    if flutter_run:
        # Moved out of the way before the process that reads the forms is started. On Windows that
        # one would otherwise get the same input, and hang for as long as it is waited on here.
        starter = os.dup(0)
        with open(os.devnull) as nothing:
            os.dup2(nothing.fileno(), 0)
    server.imports = Imports(data, library, start=(schemas, blanks), client=client)
    address = f"http://127.0.0.1:{port}"
    if flutter_run:
        typer.echo(f"{len(library.forms)} forms.")

        def stop_with_starter() -> None:
            while os.read(starter, 1024):  # Ends when what started this is gone, however it ended.
                pass
            server.shutdown()

        threading.Thread(target=stop_with_starter, daemon=True).start()
    else:
        typer.echo(f"{len(library.forms)} forms. Open {address}  (Ctrl+C to stop)")
        if browser:
            webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        typer.echo("Stopped.")
    finally:
        server.imports.pool.shutdown(wait=False, cancel_futures=True)
