# Import app

A Flutter web app for importing completed forms and checking what was read. It is served by
`forms serve`, which runs on this computer only. The app loads nothing from the internet.

## Start

In a VS Code terminal of this project:

```bash
flutter run
```

This starts what reads the forms and opens the app in Chrome. `r` reloads it after a change and `q` stops
both. It works because `.vscode/settings.json` puts `tool/` first on the path there, where a stand-in for
`flutter` also starts `forms serve`; every other Flutter command goes straight to Flutter. Elsewhere, run
`tool/flutter run`. What `forms serve` is given is in `work/serve.txt`, one argument a line:

```
SCHEMAS
BLANKS
--client
FOLDER
```

Ports 8765 and 8766 have to be free. After a change to the Python code, stop it and start it again.

## Build, and start without Flutter

```bash
cd app
flutter pub get
flutter build web --release --no-web-resources-cdn
cd ..
forms serve SCHEMAS BLANKS
```

`SCHEMAS` is a folder of `*.schema.json` maps and `BLANKS` a folder with the blank PDFs they were made
from. The app opens at http://127.0.0.1:8765. Keep `--no-web-resources-cdn`: without it the build would load
its drawing engine from Google, which the server blocks.

Imported copies and their values are saved unencrypted in `work/imports/`, or the folder given with
`--data`, until you delete them in the app.

## Check a form

- A chosen value shows the writing from the page, enlarged, right above what was read. Where other readings
  differ from it, those characters are marked. A long line stays in one piece: scroll or drag it sideways.
- **To check** lists what the reader was unsure of, and writing outside the blanks. Approve each value,
  correct it, or use one of the other readings offered.
- What could not be read, or has two boxes marked where one is allowed, needs an answer.
- Any other value can be corrected too. Undo brings back what was read.
- A change that is not saved yet is kept while you look at another value or form, but not if you reload the
  page.
- **Approve form** works once nothing is left to check. An approved form is locked until you reopen it.
- Reading a file again as another form discards its corrections.

In a wide window it also works without the mouse:

| Key | What it does |
|---|---|
| Up, Down | Go to the previous or next value |
| Left, Right | Move along a long line |
| Enter | Approve, or save. Opens the value if there is nothing to approve |
| E | Correct |
| 1 to 9 | Use another reading, or pick a box while correcting a set of boxes |
| Esc | Cancel the correction |

## Make a client record

With `--client FOLDER`, an approved form that has a mapping gets a **Client record** button. It asks for what
the form does not say, lists what is wrong or uncertain, and shows exactly what the record holds. It can
be saved to a file once nothing is wrong. Nothing is sent. How to write a mapping is in the
[main README](../README.md#client-records).

A saved record is also kept as `client-record.json` beside the imported copy, until the form is reopened.

## Files

Decisions are kept in `review.json` beside the imported copy. `values.json` there always holds what was
read, so it never shows corrections. Use the save button in the app for the corrected values.

## Change it

| File | What it does |
|---|---|
| `../tool/flutter_run.py` | Starting both parts with `flutter run` |
| `lib/models.dart` | What the server sends, and the wording of every problem |
| `lib/api.dart` | Requests to the server |
| `lib/files_web.dart` | Choosing, dropping and saving files in a browser |
| `lib/store.dart` | State and actions |
| `lib/import_view.dart`, `lib/page_view.dart` | The values, and the page beside them |
| `lib/entry_tile.dart` | One value, and correcting it |
| `lib/snippet.dart`, `lib/diff.dart` | The enlarged writing, and marking where two readings differ |
| `lib/client_view.dart` | The client record: its questions, problems and contents |

```bash
flutter analyze
flutter test
```

With `forms serve`, build again after a change, then reload the page.
