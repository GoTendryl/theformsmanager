import 'package:flutter/material.dart';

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
  String? _entryId;
  int _page = 1;
  bool _onPage = false; // On a narrow screen: the page instead of the list.

  Entry? get _entry => widget.item.result?.entries.where((e) => e.id == _entryId).firstOrNull;

  void _select(Entry entry) => setState(() {
    _entryId = entry.id;
    _page = entry.page ?? _page;
  });

  @override
  void dispose() {
    _search.dispose();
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
    final sure = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Approve this form?'),
        content: SingleChildScrollView(
          child: Text(
            [
              ...notices,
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
      final list = _values(result, wide);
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
    entry,
    key: ValueKey(entry.id),
    selected: entry.id == _entryId,
    locked: widget.item.approved,
    onTap: () {
      _select(entry);
      if (!wide && entry.page != null) setState(() => _onPage = true);
    },
    onDone: () => _next(entry),
  );

  /// Go on to the next value to check, starting after the one just done.
  void _next(Entry done) {
    if (!mounted || widget.store.open?.id != widget.item.id) return;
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

  Widget _values(Result result, bool wide) {
    final all = result.entries;
    final check = all.where((e) => e.toCheck).toList();
    final reviewed = all.where((e) => e.review != Review.none).toList();
    final filled = all.where((e) => !e.empty && !e.pageMissing).toList();
    final shown = _shown ??= check.isEmpty ? Shown.filled : Shown.toCheck;
    final entries = switch (shown) {
      Shown.toCheck => check,
      Shown.filled => filled,
      Shown.reviewed => reviewed,
      Shown.all => all,
    }.where((e) => e.matches(_query)).toList();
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
