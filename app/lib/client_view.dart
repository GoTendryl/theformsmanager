import 'dart:async';

import 'package:flutter/material.dart';

import 'api.dart';
import 'models.dart';
import 'store.dart';
import 'widgets.dart';

/// Exactly what would go to the client, what is wrong with it, and saving it to a file.
class ClientView extends StatefulWidget {
  const ClientView(this.store, this.item, {super.key});
  final Store store;
  final Import item;

  static Future<void> show(BuildContext context, Store store, Import item) => showDialog(
    context: context,
    builder: (context) {
      // One dialog for every width, as another one would lose the answers when the window changes.
      final narrow = MediaQuery.sizeOf(context).width < 760;
      return Dialog(
        insetPadding: narrow ? EdgeInsets.zero : null,
        shape: narrow ? const RoundedRectangleBorder() : null,
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 860),
          child: ClientView(store, item),
        ),
      );
    },
  );

  @override
  State<ClientView> createState() => _ClientViewState();
}

class _ClientViewState extends State<ClientView> {
  final _answers = <String, String>{};
  ClientRecord? _record;
  String? _failed;
  bool _busy = true, _saved = false, _exact = false;
  Timer? _wait;
  int _asked = 0;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _wait?.cancel();
    super.dispose();
  }

  void _answer(String name, String answer, {bool typing = false}) {
    setState(() {
      _answers[name] = answer;
      _busy = true; // What is shown is no longer what would be saved.
      _saved = false;
    });
    _asked++; // An answer still on its way is about the older answers.
    _wait?.cancel();
    _wait = Timer(Duration(milliseconds: typing ? 400 : 0), _load);
  }

  Future<void> _load([String? save]) async {
    final turn = ++_asked;
    setState(() => _busy = true);
    ClientRecord? got;
    String? failed;
    try {
      got = await widget.store.api.record(widget.item, {..._answers}, save: save);
    } on ApiError catch (e) {
      failed = e.message;
    }
    if (!mounted || turn != _asked) return;
    setState(() {
      _record = got ?? _record;
      _failed = failed;
      _busy = false;
      _saved = save != null && failed == null;
    });
    if (_saved) widget.store.saveRecord(widget.item);
  }

  @override
  Widget build(BuildContext context) {
    final text = Theme.of(context).textTheme;
    final record = _record;
    final ready = record != null && record.errors.isEmpty && _failed == null && !_busy;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(24, 20, 12, 12),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text('Client record', style: text.titleLarge),
                    const SizedBox(height: 4),
                    const Text('Nothing is sent. The record can only be saved on this computer.'),
                  ],
                ),
              ),
              IconButton(
                onPressed: () => Navigator.pop(context),
                tooltip: 'Close',
                icon: const Icon(Icons.close),
              ),
            ],
          ),
        ),
        SizedBox(height: 4, child: _busy ? const LinearProgressIndicator() : null),
        const Divider(height: 1),
        Expanded(
          child: SingleChildScrollView(
            padding: const EdgeInsets.fromLTRB(24, 16, 24, 16),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                if (_failed != null) _Remarks('This did not work', [_failed!], error: true),
                if (record != null) ...[
                  for (final q in record.questions) _question(q),
                  if (record.errors.isNotEmpty)
                    _Remarks('Fix these first', record.errors, error: true),
                  if (record.warnings.isNotEmpty) _Remarks('Check these', record.warnings),
                  if (record.text != null) _contents(record),
                ],
              ],
            ),
          ),
        ),
        const Divider(height: 1),
        Padding(
          padding: const EdgeInsets.fromLTRB(24, 12, 24, 12),
          child: Row(
            children: [
              Expanded(child: Text(_saved ? 'Saved.' : '')),
              FilledButton.icon(
                onPressed: ready ? () => _load(record.digest) : null,
                icon: const Icon(Icons.download),
                label: const Text('Save to a file'),
              ),
            ],
          ),
        ),
      ],
    );
  }

  Widget _question(ClientQuestion q) => Padding(
    key: ValueKey(q.name),
    padding: const EdgeInsets.only(bottom: 16),
    child: q.options.isEmpty
        ? TextFormField(
            initialValue: _answers[q.name],
            decoration: InputDecoration(labelText: q.label, border: const OutlineInputBorder()),
            onChanged: (text) => _answer(q.name, text, typing: true),
          )
        : Wrap(
            spacing: 8,
            runSpacing: 8,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Text(q.label),
              for (final o in q.options)
                ChoiceChip(
                  label: Text(o.label),
                  selected: _answers[q.name] == o.value,
                  onSelected: (_) => _answer(q.name, o.value),
                ),
            ],
          ),
  );

  Widget _contents(ClientRecord record) {
    final text = Theme.of(context).textTheme;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            Expanded(
              child: Text(
                record.errors.isEmpty ? 'What would be sent' : 'What there is so far',
                style: text.titleMedium,
              ),
            ),
            TextButton(
              onPressed: () => setState(() => _exact = !_exact),
              child: Text(_exact ? 'Show as a list' : 'Show the exact text'),
            ),
          ],
        ),
        if (_exact)
          SelectableText(record.text!, style: text.bodySmall)
        else
          for (final part in record.parts) ...[
            Padding(
              padding: const EdgeInsets.only(top: 12, bottom: 4),
              child: Text(part.title, style: text.titleSmall),
            ),
            for (final line in part.lines) _Line(line.name, line.value),
          ],
      ],
    );
  }
}

class _Line extends StatelessWidget {
  const _Line(this.name, this.value);
  final String name;
  final String value;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.symmetric(vertical: 4),
    child: Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Expanded(
          child: Text(
            name,
            style: TextStyle(color: Theme.of(context).colorScheme.onSurfaceVariant),
          ),
        ),
        const SizedBox(width: 16),
        Expanded(child: SelectableText(value)),
      ],
    ),
  );
}

class _Remarks extends StatelessWidget {
  const _Remarks(this.title, this.lines, {this.error = false});
  final String title;
  final List<String> lines;
  final bool error;

  @override
  Widget build(BuildContext context) {
    final color = error ? Theme.of(context).colorScheme.error : checkColor(context);
    return Padding(
      padding: const EdgeInsets.only(bottom: 16),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(error ? Icons.error_outline : Icons.flag_outlined, size: 20, color: color),
          const SizedBox(width: 12),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(title, style: Theme.of(context).textTheme.titleSmall?.copyWith(color: color)),
                for (final line in lines)
                  Padding(padding: const EdgeInsets.only(top: 6), child: Text(line)),
              ],
            ),
          ),
        ],
      ),
    );
  }
}
