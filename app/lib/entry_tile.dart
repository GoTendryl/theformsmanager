import 'package:flutter/material.dart';

import 'models.dart';
import 'store.dart';
import 'widgets.dart';

/// One value. When chosen it opens up to approve or correct it.
class EntryTile extends StatefulWidget {
  const EntryTile(
    this.store,
    this.entry, {
    super.key,
    required this.selected,
    required this.locked,
    this.onTap,
    this.onDone,
  });

  final Store store;
  final Entry entry;
  final bool selected;

  /// The form is approved, so nothing can be changed.
  final bool locked;
  final VoidCallback? onTap;

  /// Called after a value was approved or corrected.
  final VoidCallback? onDone;

  @override
  State<EntryTile> createState() => _EntryTileState();
}

class _EntryTileState extends State<EntryTile> {
  bool _editing = false;

  @override
  void didUpdateWidget(EntryTile old) {
    super.didUpdateWidget(old);
    if (widget.selected && !old.selected) _reveal();
    if (!widget.selected || old.entry.id != widget.entry.id || widget.locked) _editing = false;
  }

  @override
  void initState() {
    super.initState();
    if (widget.selected) _reveal();
  }

  /// Scroll the list just enough to show all of this.
  void _reveal() => WidgetsBinding.instance.addPostFrameCallback((_) async {
    for (final policy in [
      ScrollPositionAlignmentPolicy.keepVisibleAtEnd,
      ScrollPositionAlignmentPolicy.keepVisibleAtStart,
    ]) {
      if (mounted) await Scrollable.ensureVisible(context, alignmentPolicy: policy);
    }
  });

  Future<void> _do(Future<bool> change, {bool done = true}) async {
    final onDone = widget.onDone;
    if (!await change) return;
    if (mounted) setState(() => _editing = false);
    if (done) onDone?.call();
  }

  @override
  Widget build(BuildContext context) {
    final entry = widget.entry;
    final theme = Theme.of(context);
    final scheme = theme.colorScheme;
    final quiet = theme.textTheme.bodyMedium?.copyWith(color: scheme.onSurfaceVariant);
    final page = entry.page ?? entry.formPage;
    return Material(
      color: widget.selected ? scheme.secondaryContainer : Colors.transparent,
      child: InkWell(
        onTap: widget.onTap,
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 12),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Expanded(
                    child: Text(
                      entry.label,
                      style: quiet,
                      maxLines: widget.selected ? null : 2,
                      overflow: widget.selected ? null : TextOverflow.ellipsis,
                    ),
                  ),
                  if (page != null) ...[
                    const SizedBox(width: 12),
                    Text(entry.page == null ? 'form p. $page' : 'p. $page', style: quiet),
                  ],
                ],
              ),
              const SizedBox(height: 4),
              if (!_editing) ...[
                Text(
                  entry.text ??
                      (entry.pageMissing
                          ? 'Page missing'
                          : entry.empty
                          ? 'Empty'
                          : 'Not read'),
                  style: entry.text == null
                      ? quiet?.copyWith(fontStyle: FontStyle.italic)
                      : theme.textTheme.bodyLarge?.copyWith(fontWeight: FontWeight.w500),
                ),
                if (entry.converted != null) Text('Understood as ${entry.converted}', style: quiet),
              ],
              if (entry.review == Review.none && !entry.pageMissing)
                for (final problem in entry.problems)
                  _note(context, Icons.flag_outlined, problem, checkColor(context)),
              if (entry.review != Review.none) ...[
                _note(
                  context,
                  Icons.check,
                  entry.review == Review.approved ? 'Approved' : 'Corrected',
                  scheme.primary,
                ),
                if (entry.readAs != null) Text('It was read as: ${entry.readAs}', style: quiet),
                if (entry.onlyText) Text('Kept as text, not as a date or number.', style: quiet),
              ],
              if (widget.selected && !widget.locked) ...[
                const SizedBox(height: 12),
                if (_editing)
                  AnswerEditor(
                    entry,
                    busy: widget.store.saving,
                    onSave: (answer) => _do(widget.store.correct(entry, answer)),
                    onCancel: () => setState(() => _editing = false),
                  )
                else
                  _actions(),
              ],
            ],
          ),
        ),
      ),
    );
  }

  Widget _note(BuildContext context, IconData icon, String text, Color color) => Padding(
    padding: const EdgeInsets.only(top: 4),
    child: Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Padding(
          padding: const EdgeInsets.only(top: 2, right: 6),
          child: Icon(icon, size: 16, color: color),
        ),
        Expanded(
          child: Text(text, style: Theme.of(context).textTheme.bodyMedium?.copyWith(color: color)),
        ),
      ],
    ),
  );

  Widget _actions() {
    final entry = widget.entry;
    final store = widget.store;
    VoidCallback? unlessBusy(VoidCallback act) => store.saving ? null : act;
    return Wrap(
      spacing: 8,
      runSpacing: 8,
      children: [
        if (entry.toCheck && entry.canApprove)
          FilledButton(
            onPressed: unlessBusy(() => _do(store.approve(entry))),
            child: Text(entry.answer == Answer.none ? 'Ignore' : 'Approve'),
          ),
        for (final text in entry.suggestions)
          OutlinedButton(
            onPressed: unlessBusy(() => _do(store.correct(entry, text))),
            child: Text('Change to  $text'),
          ),
        if (entry.answer != Answer.none)
          OutlinedButton(
            onPressed: unlessBusy(() {
              setState(() => _editing = true);
              _reveal();
            }),
            child: Text(entry.empty || entry.pageMissing ? 'Fill in' : 'Correct'),
          ),
        if (entry.review != Review.none)
          TextButton(
            onPressed: unlessBusy(() => _do(store.undo(entry), done: false)),
            child: const Text('Undo'),
          ),
      ],
    );
  }
}

/// Where a corrected answer is typed or chosen.
class AnswerEditor extends StatefulWidget {
  const AnswerEditor(
    this.entry, {
    super.key,
    required this.busy,
    required this.onSave,
    required this.onCancel,
  });

  final Entry entry;
  final bool busy;
  final void Function(Object? answer) onSave;
  final VoidCallback onCancel;

  @override
  State<AnswerEditor> createState() => _AnswerEditorState();
}

class _AnswerEditorState extends State<AnswerEditor> {
  late final _text = TextEditingController(
    text: widget.entry.answer == Answer.text ? widget.entry.current.firstOrNull as String? : null,
  );

  /// The chosen options. With one allowed, it starts empty unless exactly one was marked.
  late Set<Object?> _chosen = switch (widget.entry.answer) {
    Answer.one => switch (widget.entry.current.toList()) {
      [final one] when widget.entry.options.any((o) => o.value == one) => {one},
      [] when widget.entry.empty => {null},
      _ => {},
    },
    _ => {...widget.entry.current},
  };

  @override
  void dispose() {
    _text.dispose();
    super.dispose();
  }

  void _save() => widget.onSave(switch (widget.entry.answer) {
    Answer.text => _text.text,
    Answer.any => _chosen.toList(),
    _ => _chosen.single,
  });

  @override
  Widget build(BuildContext context) {
    final entry = widget.entry;
    final ready = entry.answer != Answer.one || _chosen.length == 1;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (entry.answer == Answer.text)
          TextField(
            controller: _text,
            autofocus: true,
            minLines: 1,
            maxLines: 6,
            keyboardType: TextInputType.text,
            textInputAction: TextInputAction.done,
            onSubmitted: (_) => widget.busy ? null : _save(),
            decoration: InputDecoration(
              labelText: 'What the page says',
              helperText: 'Leave it empty if nothing is written there.',
              border: const OutlineInputBorder(),
              filled: true,
              fillColor: Theme.of(context).colorScheme.surface,
            ),
          )
        else
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              for (final option in entry.options)
                if (entry.answer == Answer.any)
                  FilterChip(
                    label: Text(option.label),
                    selected: _chosen.contains(option.value),
                    onSelected: (on) => setState(
                      () => _chosen = on
                          ? {..._chosen, option.value}
                          : _chosen.difference({option.value}),
                    ),
                  )
                else
                  ChoiceChip(
                    label: Text(option.label),
                    selected: _chosen.contains(option.value),
                    onSelected: (_) => setState(() => _chosen = {option.value}),
                  ),
            ],
          ),
        const SizedBox(height: 12),
        Wrap(
          spacing: 8,
          children: [
            FilledButton(
              onPressed: ready && !widget.busy ? _save : null,
              child: const Text('Save'),
            ),
            TextButton(onPressed: widget.onCancel, child: const Text('Cancel')),
          ],
        ),
      ],
    );
  }
}
