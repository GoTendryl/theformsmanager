import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart';

import 'api.dart';
import 'files.dart';
import 'models.dart';

/// A correction that is being made and not saved yet.
class Draft {
  Draft(this.entry)
    : text = TextEditingController(
        text: entry.answer == Answer.text ? entry.current.firstOrNull as String? : null,
      ),
      chosen = _first(entry);

  final Entry entry;
  final TextEditingController text;

  /// The chosen options.
  Set<Object?> chosen;

  /// With one allowed, it starts empty unless exactly one was marked.
  static Set<Object?> _first(Entry entry) => switch (entry.answer) {
    Answer.one => switch (entry.current.toList()) {
      [final one] when entry.options.any((o) => o.value == one) => {one},
      [] when entry.empty => {null},
      _ => {},
    },
    _ => {...entry.current},
  };

  bool get changed => entry.answer == Answer.text
      ? text.text != (entry.current.firstOrNull ?? '')
      : !setEquals(chosen, _first(entry));

  /// Choose an option, or take it back if several are allowed.
  void toggle(Object? option) => chosen = entry.answer != Answer.any
      ? {option}
      : chosen.contains(option)
      ? chosen.difference({option})
      : {...chosen, option};

  bool get ready => entry.answer != Answer.one || chosen.length == 1;

  Object? get answer => switch (entry.answer) {
    Answer.text => text.text,
    Answer.any => chosen.toList(),
    _ => chosen.single,
  };
}

/// Everything the screens show, and everything a user can do.
class Store extends ChangeNotifier {
  Store(this.api, this.files) {
    _drops = files.dropped.listen(add);
    _drags = files.dragging.listen((over) {
      dragging = over;
      notifyListeners();
    });
  }

  final Api api;
  final Files files;
  late final StreamSubscription<void> _drops, _drags;
  Timer? _timer;
  bool _closed = false;

  List<FormChoice> forms = [];
  List<Import> imports = [];
  bool loaded = false;
  bool dragging = false;

  /// Files still on their way to the reader.
  int sending = 0;

  /// A decision is on its way to the server.
  bool saving = false;

  /// The chosen import, with its result once that has arrived.
  Import? open;

  /// By import and value. Kept while the user looks at something else.
  final _drafts = <(String, String), Draft>{};

  /// Shown until dismissed.
  List<String> messages = [];

  Future<void> start() => _try(() async {
    forms = await api.forms();
    await _refresh();
  });

  Future<void> pickAndAdd() async => add(await files.pick());

  Future<void> add(List<PickedFile> chosen) async {
    sending += chosen.length;
    messages = [];
    _tell();
    Import? last;
    for (final file in chosen) {
      await _try(() async => last = await api.add(file.name, await file.read()), about: file.name);
      sending--;
      _tell();
    }
    await _try(_refresh);
    if (chosen.length == 1 && last != null) await select(last!.id);
  }

  Future<void> select(String? id) async {
    open = imports.where((i) => i.id == id).firstOrNull;
    _tell();
    if (id != null) await _try(() => _load(id));
  }

  Draft? draft(Import item, Entry entry) => _drafts[(item.id, entry.id)];

  /// Changes that were typed or chosen but not saved.
  int unsaved(Import item) =>
      _drafts.entries.where((d) => d.key.$1 == item.id && d.value.changed).length;

  void edit(Import item, Entry entry) {
    _drafts.putIfAbsent((item.id, entry.id), () => Draft(entry));
    _tell();
  }

  void toggle(Draft draft, Object? option) {
    draft.toggle(option);
    _tell();
  }

  void dropDraft(Import item, Entry entry) {
    if (_drafts.remove((item.id, entry.id)) != null) _tell();
  }

  void _dropDrafts(String id) => _drafts.removeWhere((key, _) => key.$1 == id);

  Future<void> readAs(Import item, String form) => _try(() async {
    await api.readAs(item.id, form);
    _dropDrafts(item.id);
    await _refresh();
  });

  Future<bool> approve(Entry entry) => _review(entry, 'approve');
  Future<bool> correct(Entry entry, Object? answer) => _review(entry, 'correct', answer);
  Future<bool> undo(Entry entry) => _review(entry, 'undo');

  Future<bool> _review(Entry entry, String action, [Object? answer]) => _change((item) async {
    final now = await api.review(item, entry.id, action, answer);
    _drafts.remove((item.id, entry.id));
    return now;
  });

  /// Approve the open form as a whole, or reopen it.
  Future<bool> approveForm(bool approved) => _change((item) async {
    final now = await api.approve(item, approved);
    _dropDrafts(item.id);
    return now;
  });

  /// One change at a time, so that a double click does nothing twice. True if it was made.
  Future<bool> _change(Future<Import> Function(Import) act) async {
    final item = open;
    if (item == null || saving) return false;
    saving = true;
    _tell();
    var done = false;
    await _try(() async {
      final now = await act(item);
      if (open?.id == now.id) open = now;
      imports = [for (final i in imports) i.id == now.id ? now : i];
      done = true;
    });
    saving = false;
    _tell();
    return done;
  }

  Future<void> delete(Import item) => _try(() async {
    await api.delete(item.id);
    _dropDrafts(item.id);
    if (open?.id == item.id) open = null;
    await _refresh();
  });

  void saveValues(Import item) => files.save(api.valuesUrl(item.id));
  void saveRecord(Import item) => files.save(api.recordUrl(item.id));

  void dismissMessages() {
    messages = [];
    _tell();
  }

  Future<void> _load(String id) async {
    final item = await api.import(id);
    if (open?.id == id) open = item; // Unless the user has moved on.
    _tell();
  }

  Future<void> _refresh() async {
    imports = await api.imports();
    loaded = true;
    final shown = open;
    if (shown != null) {
      final now = imports.where((i) => i.id == shown.id).firstOrNull;
      if (now == null) {
        open = null;
      } else if (now.status != shown.status || now.form != shown.form) {
        await _load(shown.id);
      }
    }
    _tell();
    _timer?.cancel();
    if (!_closed && imports.any((i) => i.status == ImportStatus.working)) {
      _timer = Timer(const Duration(seconds: 1), () => _try(_refresh));
    }
  }

  Future<void> _try(Future<void> Function() act, {String? about}) async {
    try {
      await act();
    } on ApiError catch (e) {
      final text = about == null ? e.message : '$about: ${e.message}';
      if (!messages.contains(text)) messages = [...messages, text];
      _tell();
    }
  }

  void _tell() {
    if (!_closed) notifyListeners();
  }

  @override
  void dispose() {
    _closed = true;
    _timer?.cancel();
    _drops.cancel();
    _drags.cancel();
    super.dispose();
  }
}
