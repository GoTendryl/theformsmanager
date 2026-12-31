import 'package:flutter/material.dart';

import 'models.dart';
import 'store.dart';

/// The colour of anything that needs a look. The same meaning everywhere.
Color checkColor(BuildContext context) => Theme.of(context).brightness == Brightness.light
    ? const Color(0xFF8F4E00)
    : const Color(0xFFFFB870);

class ImportList extends StatelessWidget {
  const ImportList(this.store, {super.key});
  final Store store;

  @override
  Widget build(BuildContext context) {
    final text = Theme.of(context).textTheme;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(20, 20, 20, 12),
          child: Text('Completed forms', style: text.titleLarge),
        ),
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 20),
          child: FilledButton.icon(
            onPressed: store.pickAndAdd,
            icon: const Icon(Icons.upload_file),
            label: const Text('Import PDFs'),
          ),
        ),
        const SizedBox(height: 12),
        if (store.sending > 0) const LinearProgressIndicator(),
        Expanded(
          child: ListView(children: [for (final item in store.imports) _ImportTile(store, item)]),
        ),
      ],
    );
  }
}

class _ImportTile extends StatelessWidget {
  const _ImportTile(this.store, this.item);
  final Store store;
  final Import item;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final (icon, color) = switch (item.status) {
      ImportStatus.working => (null, null),
      ImportStatus.failed => (Icons.error_outline, scheme.error),
      ImportStatus.chooseForm => (Icons.help_outline, checkColor(context)),
      ImportStatus.read when item.toCheck > 0 => (Icons.flag_outlined, checkColor(context)),
      ImportStatus.read when item.approved => (Icons.check_circle, scheme.primary),
      ImportStatus.read => (Icons.check_circle_outline, scheme.primary),
    };
    return ListTile(
      selected: store.open?.id == item.id,
      selectedTileColor: scheme.secondaryContainer,
      selectedColor: scheme.onSecondaryContainer,
      contentPadding: const EdgeInsets.symmetric(horizontal: 20, vertical: 2),
      leading: SizedBox.square(
        dimension: 24,
        child: icon == null
            ? const Padding(
                padding: EdgeInsets.all(3),
                child: CircularProgressIndicator(strokeWidth: 2.5),
              )
            : Icon(icon, color: color),
      ),
      title: Text(item.title ?? item.name, maxLines: 2, overflow: TextOverflow.ellipsis),
      subtitle: Text(
        item.title == null ? item.statusText : '${item.statusText}\n${item.name}',
        maxLines: 2,
        overflow: TextOverflow.ellipsis,
      ),
      onTap: () => store.select(item.id),
    );
  }
}

/// Shown when there is nothing else to show.
class DropArea extends StatelessWidget {
  const DropArea(this.store, {super.key});
  final Store store;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Center(
      child: SingleChildScrollView(
        padding: const EdgeInsets.all(24),
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 460),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(Icons.upload_file, size: 48, color: theme.colorScheme.primary),
              const SizedBox(height: 16),
              Text(
                'Drop completed forms here',
                style: theme.textTheme.headlineSmall,
                textAlign: TextAlign.center,
              ),
              const SizedBox(height: 8),
              Text(
                'PDF files, digital or scanned. The form is recognised for you, and the files stay '
                'on this computer.',
                style: theme.textTheme.bodyLarge,
                textAlign: TextAlign.center,
              ),
              const SizedBox(height: 24),
              FilledButton.icon(
                onPressed: store.sending > 0 ? null : store.pickAndAdd,
                icon: const Icon(Icons.folder_open),
                label: const Text('Choose PDFs'),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

/// Covers the window while files are held over it.
class DropCover extends StatelessWidget {
  const DropCover({super.key});

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return IgnorePointer(
      child: ColoredBox(
        color: theme.colorScheme.primaryContainer.withValues(alpha: 0.94),
        child: Center(
          child: Text(
            'Let go to import',
            style: theme.textTheme.headlineMedium?.copyWith(
              color: theme.colorScheme.onPrimaryContainer,
            ),
          ),
        ),
      ),
    );
  }
}

/// A strip across the top for things that concern the whole file.
class Notice extends StatelessWidget {
  const Notice(this.lines, {super.key, this.icon = Icons.flag_outlined, this.onClose});
  final List<String> lines;
  final IconData icon;
  final VoidCallback? onClose;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Material(
      color: scheme.surfaceContainerHigh,
      child: Padding(
        padding: const EdgeInsets.fromLTRB(20, 8, 8, 8),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Icon(icon, size: 20, color: checkColor(context)),
            ),
            const SizedBox(width: 12),
            Expanded(
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxHeight: 132, minHeight: 32),
                child: SingleChildScrollView(
                  padding: const EdgeInsets.symmetric(vertical: 6),
                  child: Text(lines.join('\n')),
                ),
              ),
            ),
            if (onClose != null)
              IconButton(onPressed: onClose, tooltip: 'Dismiss', icon: const Icon(Icons.close)),
          ],
        ),
      ),
    );
  }
}

/// A list of all mapped forms to pick one from.
class FormPicker extends StatefulWidget {
  const FormPicker(this.forms, {super.key, required this.onPick});
  final List<FormChoice> forms;
  final void Function(FormChoice) onPick;

  @override
  State<FormPicker> createState() => _FormPickerState();
}

class _FormPickerState extends State<FormPicker> {
  String _query = '';

  @override
  Widget build(BuildContext context) {
    final words = _query.toLowerCase().split(' ');
    final found = [
      for (final f in widget.forms)
        if (words.every(f.title.toLowerCase().contains)) f,
    ];
    return Column(
      children: [
        TextField(
          autofocus: true,
          decoration: const InputDecoration(
            labelText: 'Find a form',
            prefixIcon: Icon(Icons.search),
            border: OutlineInputBorder(),
          ),
          onChanged: (text) => setState(() => _query = text.trim()),
        ),
        const SizedBox(height: 8),
        Expanded(
          child: found.isEmpty
              ? const Center(child: Text('No form has that name.'))
              : ListView(
                  children: [
                    for (final f in found)
                      ListTile(title: Text(f.title), onTap: () => widget.onPick(f)),
                  ],
                ),
        ),
      ],
    );
  }
}
