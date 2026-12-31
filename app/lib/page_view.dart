import 'package:flutter/material.dart';

import 'models.dart';

/// A page of the copy, with the blanks that were read marked on it.
class PagePane extends StatefulWidget {
  const PagePane({
    super.key,
    required this.url,
    required this.count,
    required this.page,
    required this.entries,
    required this.selected,
    required this.onPage,
    required this.onSelect,
  });

  final String Function(int page) url;
  final int count;
  final int page;
  final List<Entry> entries;
  final Entry? selected;
  final void Function(int page) onPage;
  final void Function(Entry) onSelect;

  @override
  State<PagePane> createState() => _PagePaneState();
}

class _PagePaneState extends State<PagePane> {
  final _down = ScrollController();
  final _across = ScrollController();
  double _zoom = 1;
  ImageStream? _stream;
  late final _listener = ImageStreamListener(
    (info, _) {
      final ratio = info.image.width / info.image.height;
      info.dispose();
      if (mounted) setState(() => _ratio = ratio);
      _reveal();
    },
    onError: (_, _) {
      if (mounted) setState(() => _failed = true);
    },
  );
  double? _ratio;
  bool _failed = false;
  Size _size = Size.zero;
  Size _window = Size.zero;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _fetch();
  }

  @override
  void didUpdateWidget(PagePane old) {
    super.didUpdateWidget(old);
    if (old.page != widget.page || old.url(1) != widget.url(1)) {
      _ratio = null;
      _failed = false;
      _fetch();
    }
    if (old.selected?.id != widget.selected?.id) _reveal();
  }

  void _fetch() {
    final stream = NetworkImage(
      widget.url(widget.page),
    ).resolve(createLocalImageConfiguration(context));
    if (stream.key == _stream?.key) return;
    _stream?.removeListener(_listener);
    _stream = stream..addListener(_listener);
  }

  /// Bring the chosen blank into sight once the page is laid out.
  void _reveal() => WidgetsBinding.instance.addPostFrameCallback((_) {
    final box = widget.selected?.boxes.firstOrNull;
    if (!mounted || box == null || _ratio == null || !_down.hasClients) return;
    void move(ScrollController c, double middle, double length, double window) => c.animateTo(
      (middle * length - window / 2).clamp(0, c.position.maxScrollExtent).toDouble(),
      duration: const Duration(milliseconds: 200),
      curve: Curves.easeOut,
    );
    move(_down, (box.top + box.bottom) / 2, _size.height, _window.height);
    if (_across.hasClients) {
      move(_across, (box.left + box.right) / 2, _size.width, _window.width);
    }
  });

  @override
  void dispose() {
    _stream?.removeListener(_listener);
    _down.dispose();
    _across.dispose();
    super.dispose();
  }

  void _setZoom(double zoom) {
    setState(() => _zoom = zoom.clamp(1, 4).toDouble());
    _reveal();
  }

  void _tap(Offset at) {
    final x = at.dx / _size.width, y = at.dy / _size.height;
    const near = 0.006;
    for (final entry in widget.entries) {
      if (entry.page != widget.page) continue;
      for (final b in entry.boxes) {
        if (x > b.left - near && x < b.right + near && y > b.top - near && y < b.bottom + near) {
          widget.onSelect(entry);
          return;
        }
      }
    }
  }

  @override
  Widget build(BuildContext context) => Column(
    children: [
      _bar(),
      Expanded(
        child: ColoredBox(
          color: Theme.of(context).colorScheme.surfaceContainerHighest,
          child: _failed
              ? const Center(child: Text('This page could not be drawn.'))
              : _ratio == null
              ? const Center(child: CircularProgressIndicator())
              : LayoutBuilder(builder: _picture),
        ),
      ),
    ],
  );

  Widget _bar() => Padding(
    padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
    child: Row(
      children: [
        IconButton(
          onPressed: widget.page > 1 ? () => widget.onPage(widget.page - 1) : null,
          tooltip: 'Previous page',
          icon: const Icon(Icons.chevron_left),
        ),
        Text('Page ${widget.page} of ${widget.count}'),
        IconButton(
          onPressed: widget.page < widget.count ? () => widget.onPage(widget.page + 1) : null,
          tooltip: 'Next page',
          icon: const Icon(Icons.chevron_right),
        ),
        const Spacer(),
        IconButton(
          onPressed: _zoom > 1 ? () => _setZoom(_zoom / 1.4) : null,
          tooltip: 'Zoom out',
          icon: const Icon(Icons.zoom_out),
        ),
        IconButton(
          onPressed: _zoom < 4 ? () => _setZoom(_zoom * 1.4) : null,
          tooltip: 'Zoom in',
          icon: const Icon(Icons.zoom_in),
        ),
      ],
    ),
  );

  /// Empty blanks are only marked once chosen, to keep the page calm.
  Entry? get _chosenEmpty {
    final e = widget.selected;
    return e != null && e.empty && e.page == widget.page ? e : null;
  }

  Widget _picture(BuildContext context, BoxConstraints window) {
    const margin = 16.0;
    final width = (window.maxWidth - 2 * margin).clamp(80, 1000).toDouble() * _zoom;
    _size = Size(width, width / _ratio!);
    _window = window.biggest;
    return Scrollbar(
      controller: _down,
      child: SingleChildScrollView(
        controller: _down,
        child: SingleChildScrollView(
          controller: _across,
          scrollDirection: Axis.horizontal,
          child: ConstrainedBox(
            constraints: BoxConstraints(minWidth: window.maxWidth),
            child: Center(
              child: Padding(
                padding: const EdgeInsets.all(margin),
                child: GestureDetector(
                  onTapUp: (d) => _tap(d.localPosition),
                  child: CustomPaint(
                    foregroundPainter: _Marks(
                      [
                        for (final e in widget.entries)
                          if (e.page == widget.page && !e.empty) e,
                        ?_chosenEmpty,
                      ],
                      widget.selected,
                      // The page is white in both themes, so these do not change with it.
                      plain: const Color(0xFF1D5C96),
                      check: const Color(0xFFB45F00),
                    ),
                    child: Image.network(
                      widget.url(widget.page),
                      width: _size.width,
                      height: _size.height,
                      fit: BoxFit.fill,
                      filterQuality: FilterQuality.medium,
                      semanticLabel: 'Page ${widget.page} of the imported copy',
                    ),
                  ),
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _Marks extends CustomPainter {
  _Marks(this.entries, this.selected, {required this.plain, required this.check});
  final List<Entry> entries;
  final Entry? selected;
  final Color plain;
  final Color check;

  @override
  void paint(Canvas canvas, Size size) {
    for (final entry in entries) {
      final color = entry.toCheck ? check : plain;
      final chosen = entry == selected;
      for (final b in entry.boxes) {
        final shape = RRect.fromRectAndRadius(
          Rect.fromLTRB(
            b.left * size.width,
            b.top * size.height,
            b.right * size.width,
            b.bottom * size.height,
          ).inflate(chosen ? 3 : 1),
          const Radius.circular(3),
        );
        canvas.drawRRect(shape, Paint()..color = color.withValues(alpha: chosen ? 0.18 : 0.08));
        if (chosen || entry.toCheck) {
          canvas.drawRRect(
            shape,
            Paint()
              ..color = color
              ..style = PaintingStyle.stroke
              ..strokeWidth = chosen ? 2.5 : 1.2,
          );
        }
      }
    }
  }

  @override
  bool shouldRepaint(_Marks old) => old.entries != entries || old.selected != selected;
}
