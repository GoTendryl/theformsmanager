import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'client_view.dart';
import 'entry_tile.dart';
import 'models.dart';
import 'page_view.dart';
import 'store.dart';
import 'widgets.dart';

enum Shown { toCheck, filled, reviewed, all }

/// One import: what was read, beside the page it was read from.
class ImportView extends StatefulWidget {
  const ImportView(this.store, this.item, {super.key, this.onBack});
  final Store store;
  final Import item;
  final VoidCallback? onBack;

  @override
  State<ImportView> createState() => _ImportViewState();
}

class _ImportViewState extends State<ImportView> {
  Shown? _shown;
  String _query = '';
  final _search = TextEditingController();
  final _keys = FocusNode(debugLabel: 'values');
  final _sideways = ScrollController(); // Along the enlarged writing of the chosen value.
  String? _entryId;
  int _page = 1;
  bool _onPage = false; // On a narrow screen: the page instead of the list.

  Entry? get _entry => widget.item.result?.entries.where((e) => e.id == _entryId).firstOrNull;

  void _select(Entry entry) {
    final left = _entry;
    if (left != null && left.id != entry.id) {
      final draft = widget.store.draft(widget.item, left);
      if (draft != null && !draft.changed) widget.store.dropDraft(widget.item, left);
    }
    setState(() {
      _entryId = entry.id;
      _page = entry.page ?? _page;
    });
    // While something is being typed, its own box has the keys.
    if (widget.store.draft(widget.item, entry) == null) _keys.requestFocus();
  }

  /// Checking without the mouse. Only while no text box or button has the focus.
  KeyEventResult _onKey(FocusNode node, KeyEvent event) {
    if (!node.hasPrimaryFocus || event is KeyUpEvent) return KeyEventResult.ignored;
    final keyboard = HardwareKeyboard.instance;
    if (keyboard.isControlPressed || keyboard.isMetaPressed || keyboard.isAltPressed) {
      return KeyEventResult.ignored;
    }
    final result = widget.item.result;
    if (result == null) return KeyEventResult.ignored;
    final key = event.logicalKey;
    final step = switch (key) {
      LogicalKeyboardKey.arrowDown => 1,
      LogicalKeyboardKey.arrowUp => -1,
      _ => 0,
    };
    if (step != 0) {
      final listed = _listed(result);
      final at = listed.indexWhere((e) => e.id == _entryId);
      final to = at < 0 ? (step > 0 ? 0 : listed.length - 1) : at + step;
      if (to >= 0 && to < listed.length) _select(listed[to]);
      return KeyEventResult.handled;
    }
    final along = switch (key) {
      LogicalKeyboardKey.arrowRight => 1,
      LogicalKeyboardKey.arrowLeft => -1,
      _ => 0,
    };
    if (along != 0 && _sideways.hasClients) {
      final at = _sideways.positions.last;
      at.animateTo(
        (at.pixels + along * at.viewportDimension * 0.6).clamp(0, at.maxScrollExtent),
        duration: const Duration(milliseconds: 150),
        curve: Curves.easeOut,
      );
      return KeyEventResult.handled;
    }
    final entry = _entry;
    // Held down, Enter must not run through the whole list.
    if (entry == null || widget.item.approved || event is KeyRepeatEvent) {
      return KeyEventResult.ignored;
    }
    final store = widget.store;
    Future<void> act(Future<bool> change) async {
      if (await change) _done(entry);
    }

    final number = int.tryParse(event.character ?? '') ?? 0;
    // Text has its own box for the keys, so an open draft here is a choice between boxes.
    if (store.draft(widget.item, entry) case final draft?) {
      if (key == LogicalKeyboardKey.escape) {
        store.dropDraft(widget.item, entry);
      } else if (key == LogicalKeyboardKey.enter && draft.ready) {
        act(store.correct(entry, draft.answer));
      } else if (number >= 1 && number <= entry.options.length) {
        store.toggle(draft, entry.options[number - 1].value);
      } else {
        return KeyEventResult.ignored;
      }
      return KeyEventResult.handled;
    }
    if (key == LogicalKeyboardKey.enter && entry.toCheck && entry.canApprove) {
      act(store.approve(entry));
    } else if ((key == LogicalKeyboardKey.enter || key == LogicalKeyboardKey.keyE) &&
        entry.answer != Answer.none) {
      store.edit(widget.item, entry);
    } else if (number >= 1 && number <= entry.suggestions.length) {
      act(store.correct(entry, entry.suggestions[number - 1]));
    } else {
      return KeyEventResult.ignored;
    }
    return KeyEventResult.handled;
  }

  @override
  void dispose() {
    _search.dispose();
    _keys.dispose();
    _sideways.dispose();
    super.dispose();
  }

  @override
  void didUpdateWidget(ImportView old) {
    super.didUpdateWidget(old);
    if (widget.item.status != ImportStatus.read || old.item.form != widget.item.form) {
      _entryId = null;
      _shown = null;
      _page = 1;
    }
  }

  @override
  Widget build(BuildContext context) {
    final item = widget.item;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _header(context),
        const Divider(height: 1),
        Expanded(
          child: switch (item.status) {
            ImportStatus.working => _message(
              'Reading this file. A long scan can take a minute.',
              busy: true,
            ),
            ImportStatus.failed => _message(item.errorText),
            ImportStatus.chooseForm => _chooser(),
            ImportStatus.read when item.result == null => _message('Loading…', busy: true),
            ImportStatus.read => _result(item.result!),
          },
        ),
      ],
    );
  }

  Widget _header(BuildContext context) {
    final item = widget.item;
    final text = Theme.of(context).textTheme;
    return Padding(
      padding: const EdgeInsets.fromLTRB(12, 12, 12, 12),
      child: Row(
        children: [
          if (widget.onBack != null)
            IconButton(
              onPressed: widget.onBack,
              tooltip: 'Back',
              icon: const Icon(Icons.arrow_back),
            )
          else
            const SizedBox(width: 8),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  item.title ?? item.name,
                  style: text.titleLarge,
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                ),
                if (item.title != null)
                  Text(
                    item.name,
                    style: text.bodyMedium,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                  ),
              ],
            ),
          ),
          if (item.result != null) ...[_approval(item), const SizedBox(width: 8)],
          if (item.hasMapping && item.approved) _clientRecord(item),
          if (item.status == ImportStatus.read)
            IconButton(
              onPressed: () => widget.store.saveValues(item),
              tooltip: item.approved ? 'Save the values as JSON' : 'Save a draft as JSON',
              icon: const Icon(Icons.download),
            ),
          if (item.status != ImportStatus.working && !item.approved)
            IconButton(
              onPressed: _changeForm,
              tooltip: 'Read as another form',
              icon: const Icon(Icons.swap_horiz),
            ),
          IconButton(
            onPressed: _delete,
            tooltip: 'Delete this import',
            icon: const Icon(Icons.delete_outline),
          ),
        ],
      ),
    );
  }

  Widget _clientRecord(Import item) {
    void show() => ClientView.show(context, widget.store, item);
    const icon = Icon(Icons.assignment_outlined);
    return MediaQuery.sizeOf(context).width < 900
        ? IconButton(onPressed: show, tooltip: 'Client record', icon: icon)
        : FilledButton.icon(onPressed: show, icon: icon, label: const Text('Client record'));
  }

  Widget _approval(Import item) {
    final busy = widget.store.saving;
    if (item.approved) {
      return OutlinedButton.icon(
        onPressed: busy ? null : () => widget.store.approveForm(false),
        icon: const Icon(Icons.lock_open),
        label: const Text('Reopen'),
      );
    }
    return Tooltip(
      message: item.toCheck == 0
          ? 'Everything has been checked'
          : 'First check the ${item.toCheck} marked ${item.toCheck == 1 ? 'value' : 'values'}',
      child: FilledButton(
        onPressed: item.toCheck > 0 || busy ? null : _approveForm,
        child: const Text('Approve form'),
      ),
    );
  }

  Future<void> _approveForm() async {
    final notices = widget.item.result!.notices;
    final unsaved = widget.store.unsaved(widget.item);
    final sure = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Approve this form?'),
        content: SingleChildScrollView(
          child: Text(
            [
              ...notices,
              if (unsaved > 0)
                unsaved == 1
                    ? 'One change you made is not saved, and will be lost.'
                    : '$unsaved changes you made are not saved, and will be lost.',
              'All its values will count as checked, including those that were not marked. '
                  'You can reopen it later.',
            ].join('\n\n'),
          ),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(context, true), child: const Text('Approve')),
        ],
      ),
    );
    if (sure ?? false) await widget.store.approveForm(true);
  }

  Widget _message(String text, {bool busy = false}) => Center(
    child: Padding(
      padding: const EdgeInsets.all(24),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          if (busy) ...[const CircularProgressIndicator(), const SizedBox(height: 20)],
          Text(text, textAlign: TextAlign.center),
        ],
      ),
    ),
  );

  Widget _chooser() => Center(
    child: ConstrainedBox(
      constraints: const BoxConstraints(maxWidth: 560),
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(
              widget.item.title == null
                  ? 'Which form is this? It was not recognised.'
                  : 'No page matches ${widget.item.title}. Which form is this?',
              style: Theme.of(context).textTheme.titleMedium,
            ),
            const SizedBox(height: 16),
            Expanded(
              child: FormPicker(
                widget.store.forms,
                onPick: (f) => widget.store.readAs(widget.item, f.name),
              ),
            ),
          ],
        ),
      ),
    ),
  );

  Widget _result(Result result) => LayoutBuilder(
    builder: (context, size) {
      final wide = size.maxWidth >= 760;
      final entry = _entry;
      final list = Focus(
        focusNode: _keys,
        autofocus: true,
        onKeyEvent: _onKey,
        child: _values(result, wide),
      );
      final page = PagePane(
        url: (n) => widget.store.api.pageUrl(widget.item.id, n),
        count: result.pageCount,
        page: _page,
        entries: result.entries,
        selected: entry,
        onPage: (n) => setState(() {
          _page = n;
          _entryId = null;
        }),
        onSelect: _selectOnPage,
      );
      return Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (result.notices.isNotEmpty) Notice(result.notices),
          Expanded(
            child: wide
                ? Row(
                    children: [
                      SizedBox(width: (size.maxWidth * 0.42).clamp(340, 480), child: list),
                      const VerticalDivider(width: 1),
                      Expanded(child: page),
                    ],
                  )
                : Column(
                    children: [
                      Padding(
                        padding: const EdgeInsets.only(top: 12),
                        child: SegmentedButton<bool>(
                          segments: const [
                            ButtonSegment(value: false, label: Text('Values')),
                            ButtonSegment(value: true, label: Text('Page')),
                          ],
                          selected: {_onPage},
                          onSelectionChanged: (s) => setState(() => _onPage = s.first),
                        ),
                      ),
                      Expanded(child: _onPage ? page : list),
                      if (_onPage && entry != null)
                        ConstrainedBox(
                          constraints: BoxConstraints(maxHeight: size.maxHeight * 0.45),
                          child: SingleChildScrollView(child: _tile(entry, wide: false)),
                        ),
                    ],
                  ),
          ),
        ],
      );
    },
  );

  /// Chosen on the page, so it may not be among the values listed now.
  void _selectOnPage(Entry entry) {
    final listed = switch (_shown) {
      Shown.toCheck => entry.toCheck,
      Shown.reviewed => entry.review != Review.none,
      Shown.filled => !entry.empty && !entry.pageMissing,
      _ => true,
    };
    if (!listed) _shown = entry.empty ? Shown.all : Shown.filled;
    if (!entry.matches(_query)) {
      _search.clear();
      _query = '';
    }
    _select(entry);
  }

  Widget _tile(Entry entry, {required bool wide}) => EntryTile(
    widget.store,
    widget.item,
    entry,
    key: ValueKey(entry.id),
    selected: entry.id == _entryId,
    locked: widget.item.approved,
    onTap: () {
      _select(entry);
      if (!wide && entry.page != null) setState(() => _onPage = true);
    },
    sideways: entry.id == _entryId ? _sideways : null,
    onDone: ({required next}) => next ? _done(entry) : _keys.requestFocus(),
  );

  /// Go on to the next value to check, starting after the one just done.
  void _done(Entry done) {
    if (!mounted || widget.store.open?.id != widget.item.id) return;
    _keys.requestFocus();
    // From the store, as this widget has not been given the change yet.
    final all = widget.store.open?.result?.entries ?? const <Entry>[];
    final at = all.indexWhere((e) => e.id == done.id);
    final next = [...all.skip(at + 1), ...all.take(at + 1)].where((e) => e.toCheck).firstOrNull;
    if (!done.toCheck) return; // A change to something that was not marked: stay there.
    if (next == null) {
      setState(() {
        _entryId = null;
        _onPage = false;
      });
    } else {
      _select(next);
    }
  }

  /// The values in the list now.
  List<Entry> _listed(Result result) => switch (_shown) {
    Shown.toCheck => result.entries.where((e) => e.toCheck),
    Shown.filled => result.entries.where((e) => !e.empty && !e.pageMissing),
    Shown.reviewed => result.entries.where((e) => e.review != Review.none),
    _ => result.entries,
  }.where((e) => e.matches(_query)).toList();

  Widget _values(Result result, bool wide) {
    final all = result.entries;
    final check = all.where((e) => e.toCheck).toList();
    final reviewed = all.where((e) => e.review != Review.none).toList();
    final filled = all.where((e) => !e.empty && !e.pageMissing).toList();
    final shown = _shown ??= check.isEmpty ? Shown.filled : Shown.toCheck;
    final entries = _listed(result);
    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(20, 12, 20, 0),
          child: TextField(
            controller: _search,
            decoration: const InputDecoration(
              hintText: 'Search labels and values',
              prefixIcon: Icon(Icons.search),
              border: OutlineInputBorder(),
              isDense: true,
            ),
            onChanged: (text) => setState(() => _query = text),
          ),
        ),
        Padding(
          padding: const EdgeInsets.fromLTRB(20, 10, 20, 10),
          child: Align(
            alignment: Alignment.centerLeft,
            child: Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                for (final (value, label) in [
                  (Shown.toCheck, 'To check (${check.length})'),
                  (Shown.filled, 'Filled (${filled.length})'),
                  (Shown.reviewed, 'Reviewed (${reviewed.length})'),
                  (Shown.all, 'All (${all.length})'),
                ])
                  ChoiceChip(
                    label: Text(label),
                    showCheckmark: false,
                    labelPadding: const EdgeInsets.symmetric(horizontal: 2),
                    selected: shown == value,
                    onSelected: (_) => setState(() => _shown = value),
                  ),
              ],
            ),
          ),
        ),
        Expanded(
          child: entries.isEmpty
              ? _message(
                  _query.isNotEmpty
                      ? 'Nothing here matches your search.'
                      : switch (shown) {
                          Shown.toCheck when widget.item.approved => 'This form is approved.',
                          Shown.toCheck => 'Nothing left to check. You can approve the form.',
                          Shown.reviewed => 'Nothing was reviewed yet.',
                          _ => 'Nothing was filled in.',
                        },
                )
              // Not a lazy list, so that a value chosen on the page can be scrolled to.
              : SingleChildScrollView(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      for (final (i, entry) in entries.indexed) ...[
                        if (i > 0) const Divider(height: 1, indent: 20, endIndent: 20),
                        _tile(entry, wide: wide),
                      ],
                    ],
                  ),
                ),
        ),
        if (wide && !widget.item.approved && entries.isNotEmpty)
          Padding(
            padding: const EdgeInsets.fromLTRB(20, 8, 20, 8),
            child: Text(
              'Keys: up and down to move, Enter to approve or save, E to correct, Esc to cancel, '
              'numbers to pick another reading or a box',
              style: Theme.of(context).textTheme.bodySmall,
            ),
          ),
      ],
    );
  }

  Future<void> _changeForm() async {
    final form = await showDialog<FormChoice>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Read as another form'),
        content: SizedBox(
          width: 480,
          height: 440,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (widget.item.result?.entries.any((e) => e.review != Review.none) ?? false)
                const Padding(
                  padding: EdgeInsets.only(bottom: 16),
                  child: Text('Your corrections and approvals of this form will be lost.'),
                ),
              Expanded(
                child: FormPicker(widget.store.forms, onPick: (f) => Navigator.pop(context, f)),
              ),
            ],
          ),
        ),
        actions: [TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancel'))],
      ),
    );
    if (form != null) await widget.store.readAs(widget.item, form.name);
  }

  Future<void> _delete() async {
    final sure = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Delete this import?'),
        content: const Text(
          "The app's copy, your corrections and the values read from it are deleted. Your own file is not touched.",
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(context, true), child: const Text('Delete')),
        ],
      ),
    );
    if (sure ?? false) await widget.store.delete(widget.item);
  }
}
