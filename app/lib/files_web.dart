import 'dart:async';
import 'dart:js_interop';

import 'package:web/web.dart' as web;

import 'files.dart';

class WebFiles implements Files {
  WebFiles() {
    void on(String event, void Function(web.DragEvent) act) => web.window.addEventListener(
      event,
      ((web.DragEvent e) {
        // Otherwise the browser would leave the app and open the file.
        e.preventDefault();
        act(e);
      }).toJS,
    );
    on('dragover', (_) => _setDragging(true));
    on('dragleave', (e) {
      if (e.relatedTarget == null) _setDragging(false);
    });
    on('drop', (e) {
      _setDragging(false);
      final files = _list(e.dataTransfer?.files);
      if (files.isNotEmpty) _dropped.add(files);
    });
  }

  final _dropped = StreamController<List<PickedFile>>.broadcast();
  final _dragging = StreamController<bool>.broadcast();
  bool _over = false;

  void _setDragging(bool over) {
    if (over != _over) _dragging.add(_over = over);
  }

  @override
  Stream<List<PickedFile>> get dropped => _dropped.stream;

  @override
  Stream<bool> get dragging => _dragging.stream;

  @override
  Future<List<PickedFile>> pick() {
    final done = Completer<List<PickedFile>>();
    final input = web.HTMLInputElement()
      ..type = 'file'
      ..multiple = true
      ..accept = '.pdf,application/pdf'
      ..style.display = 'none';
    void finish(web.Event _) {
      if (!done.isCompleted) done.complete(_list(input.files));
      input.remove();
    }

    input
      ..addEventListener('change', finish.toJS)
      ..addEventListener('cancel', finish.toJS);
    web.document.body!.append(input);
    input.click();
    return done.future;
  }

  @override
  void save(String url) {
    final link = web.HTMLAnchorElement()
      ..href = url
      ..download = '';
    web.document.body!.append(link);
    link
      ..click()
      ..remove();
  }

  static List<PickedFile> _list(web.FileList? files) => [
    for (var i = 0; i < (files?.length ?? 0); i++)
      if (files!.item(i) case final file?)
        PickedFile(file.name, () async => (await file.arrayBuffer().toDart).toDart.asUint8List()),
  ];
}
