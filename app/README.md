# Import app

A Flutter web app for importing completed forms and checking what was read. It is served by
`forms serve`, which runs on this computer only. The app loads nothing from the internet.

## Build and start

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

- **To check** lists what the reader was unsure of, and writing outside the blanks. Approve each value,
  correct it, or use one of the other readings offered.
- What could not be read, or has two boxes marked where one is allowed, needs an answer.
- Any other value can be corrected too. Undo brings back what was read.
- **Approve form** works once nothing is left to check. An approved form is locked until you reopen it.
- Reading a file again as another form discards its corrections.

Decisions are kept in `review.json` beside the imported copy. `values.json` there always holds what was
read, so it never shows corrections. Use the save button in the app for the corrected values.

## Change it

| File | What it does |
|---|---|
| `lib/models.dart` | What the server sends, and the wording of every problem |
| `lib/api.dart` | Requests to the server |
| `lib/files_web.dart` | Choosing, dropping and saving files in a browser |
| `lib/store.dart` | State and actions |
| `lib/import_view.dart`, `lib/page_view.dart` | The values, and the page beside them |
| `lib/entry_tile.dart` | One value, and correcting it |

```bash
flutter analyze
flutter test
```

Build again after a change, then reload the page.
