import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'diff.dart';
import 'models.dart';
import 'snippet.dart';
import 'store.dart';
import 'widgets.dart';

/// One value. When chosen it opens up to approve or correct it.
class EntryTile extends StatefulWidget {
  const EntryTile(
    this.store,
    this.item,
    this.entry, {
    super.key,
    required this.selected,
    required this.locked,
    this.onTap,
    this.onDone,
    this.sideways,
  });

  final Store store;
  final Import item;
  final Entry entry;
  final bool selected;

  /// The form is approved, so nothing can be changed.
  final bool locked;
  final VoidCallback? onTap;

  /// Called after a value was approved, corrected or left as it was.
  final void Function({required bool next})? onDone;

  /// Moves along the enlarged writing.
  final ScrollController? sideways;

  @override
  State<EntryTile> createState() => _EntryTileState();
}

class _EntryTileState extends State<EntryTile> {
  @override
  void didUpdateWidget(EntryTile old) {
    super.didUpdateWidget(old);
    if (widget.selected && !old.selected) _reveal();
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

  Future<void> _do(Future<bool> change, {bool next = true}) async {
    final onDone = widget.onDone;
    if (await change) onDone?.call(next: next);
  }

  @override
  Widget build(BuildContext context) {
    final entry = widget.entry;
    final theme = Theme.of(context);
    final scheme = theme.colorScheme;
    final quiet = theme.textTheme.bodyMedium?.copyWith(color: scheme.onSurfaceVariant);
    final page = entry.page ?? entry.formPage;
    final draft = widget.locked ? null : widget.store.draft(widget.item, entry);
    final editing = widget.selected && draft != null;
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
              if (widget.selected && entry.page != null)
                Padding(
                  padding: const EdgeInsets.only(top: 4, bottom: 8),
                  child: Snippet(
                    entry,
                    widget.store.api.pageUrl(widget.item.id, entry.page!),
                    sideways: widget.sideways,
                  ),
                ),
              if (!editing) ...[
                if (entry.text case final text?)
                  DiffText(
                    text,
                    widget.selected && entry.toCheck ? entry.suggestions : const [],
                    style: theme.textTheme.bodyLarge?.copyWith(fontWeight: FontWeight.w500),
                  )
                else
                  Text(
                    entry.pageMissing
                        ? 'Page missing'
                        : entry.empty
                        ? 'Empty'
                        : 'Not read',
                    style: quiet?.copyWith(fontStyle: FontStyle.italic),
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
                if (entry.readAs case final before?)
                  DiffText(
                    before,
                    [if (entry.answer == Answer.text) ?entry.text],
                    before: 'It was read as: ',
                    style: quiet,
                  ),
                if (entry.onlyText) Text('Kept as text, not as a date or number.', style: quiet),
              ],
              if (draft != null && !widget.selected)
                _note(
                  context,
                  Icons.edit_outlined,
                  'Your change is not saved yet.',
                  checkColor(context),
                ),
              if (widget.selected && !widget.locked) ...[
                const SizedBox(height: 12),
                if (draft != null)
                  AnswerEditor(
                    draft,
                    busy: widget.store.saving,
                    onSave: () => _do(widget.store.correct(entry, draft.answer)),
                    onCancel: () {
                      widget.store.dropDraft(widget.item, entry);
                      widget.onDone?.call(next: false);
                    },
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
            style: OutlinedButton.styleFrom(
              shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(20)),
              padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 10),
            ),
            child: DiffText(text, [?entry.text], before: 'Change to  '),
          ),
        if (entry.answer != Answer.none)
          OutlinedButton(
            onPressed: unlessBusy(() {
              store.edit(widget.item, entry);
              _reveal();
            }),
            child: Text(entry.empty || entry.pageMissing ? 'Fill in' : 'Correct'),
          ),
        if (entry.review != Review.none)
          TextButton(
            onPressed: unlessBusy(() => _do(store.undo(entry), next: false)),
            child: const Text('Undo'),
          ),
      ],
    );
  }
}

/// Where a corrected answer is typed or chosen.
class AnswerEditor extends StatefulWidget {
  const AnswerEditor(
    this.draft, {
    super.key,
    required this.busy,
    required this.onSave,
    required this.onCancel,
  });

  final Draft draft;
  final bool busy;
  final VoidCallback onSave;
  final VoidCallback onCancel;

  @override
  State<AnswerEditor> createState() => _AnswerEditorState();
}

class _AnswerEditorState extends State<AnswerEditor> {
  final _box = FocusNode();

  @override
  void initState() {
    super.initState();
    // The list has the keys until now, so the box has to ask for them.
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _box.requestFocus();
    });
  }

  @override
  void dispose() {
    _box.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final draft = widget.draft;
    final entry = draft.entry;
    void toggle(Object? option) => setState(() => draft.toggle(option));
    return CallbackShortcuts(
      bindings: {const SingleActivator(LogicalKeyboardKey.escape): widget.onCancel},
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (entry.answer == Answer.text)
            TextField(
              controller: draft.text,
              focusNode: _box,
              minLines: 1,
              maxLines: 6,
              keyboardType: TextInputType.text,
              textInputAction: TextInputAction.done,
              onSubmitted: (_) => widget.busy ? null : widget.onSave(),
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
                      selected: draft.chosen.contains(option.value),
                      onSelected: (_) => toggle(option.value),
                    )
                  else
                    ChoiceChip(
                      label: Text(option.label),
                      selected: draft.chosen.contains(option.value),
                      onSelected: (_) => toggle(option.value),
                    ),
              ],
            ),
          const SizedBox(height: 12),
          Wrap(
            spacing: 8,
            children: [
              FilledButton(
                onPressed: draft.ready && !widget.busy ? widget.onSave : null,
                child: const Text('Save'),
              ),
              TextButton(onPressed: widget.onCancel, child: const Text('Cancel')),
            ],
          ),
        ],
      ),
    );
  }
}
