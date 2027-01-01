import 'dart:math';
import 'dart:ui' as ui;

import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';

import 'models.dart';

/// How much of the page's width is seen at once. Less is shown larger, and more is scrolled to.
const narrowest = 0.26, widest = 0.5;

/// The parts of the page to show for a value, as fractions of the page: one for each line, never
/// broken up. All are equally wide and begin where the line begins.
List<Rect> cuts(Entry entry) {
  const above = 0.007, beside = 0.01;
  var boxes = [for (final b in entry.boxes) Rect.fromLTRB(b.left, b.top, b.right, b.bottom)];
  if (boxes.isEmpty) return const [];
  if (entry.answer == Answer.one || entry.answer == Answer.any) {
    // The words beside a box say what it means.
    boxes = [for (final b in boxes.take(4)) Rect.fromLTRB(b.left, b.top, b.right + 0.36, b.bottom)];
  } else if (boxes.length > 3) {
    boxes = [boxes.reduce((a, b) => a.expandToInclude(b))];
  }
  final parts = [
    for (final b in boxes)
      Rect.fromLTRB(
        max(0, b.left - beside),
        max(0, b.top - above),
        min(1, b.right + beside),
        min(1, b.bottom + above),
      ),
  ];
  final width = max(narrowest, parts.map((p) => p.width).reduce(max));
  return [for (final p in parts) Rect.fromLTWH(min(p.left, 1 - width), p.top, width, p.height)];
}

/// What is on the page for one value, enlarged, to compare it with what was read.
class Snippet extends StatefulWidget {
  const Snippet(this.entry, this.url, {super.key, this.sideways});
  final Entry entry;
  final String url;

  /// Moves along a line that is too long to be seen at once.
  final ScrollController? sideways;

  @override
  State<Snippet> createState() => _SnippetState();
}

class _SnippetState extends State<Snippet> {
  ImageStream? _stream;
  ImageInfo? _page;
  bool _failed = false;
  final _own = ScrollController();
  late final _listener = ImageStreamListener(
    (info, _) {
      if (!mounted) return info.dispose();
      setState(() {
        _page?.dispose();
        _page = info;
      });
    },
    onError: (_, _) {
      if (mounted) setState(() => _failed = true);
    },
  );

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _fetch();
  }

  @override
  void didUpdateWidget(Snippet old) {
    super.didUpdateWidget(old);
    if (old.url != widget.url) _fetch();
  }

  void _fetch() {
    final stream = NetworkImage(widget.url).resolve(createLocalImageConfiguration(context));
    if (stream.key == _stream?.key) return;
    _stream?.removeListener(_listener);
    _failed = false;
    _stream = stream..addListener(_listener);
  }

  @override
  void dispose() {
    _stream?.removeListener(_listener);
    _page?.dispose();
    _own.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final parts = cuts(widget.entry);
    if (_failed || parts.isEmpty) return const SizedBox.shrink();
    final image = _page?.image;
    // Until the page is there, room is kept for it as if it were a letter-size page.
    final tall = image == null ? 11 / 8.5 : image.height / image.width;
    return LayoutBuilder(
      builder: (context, room) {
        final whole = parts.first.width;
        // Many lines are one block, which is easier to read if none of it has to be scrolled to.
        final block = parts.length == 1 && widget.entry.boxes.length > 3;
        final page =
            room.maxWidth / (block ? whole : min(whole, widest)); // The whole page's width.
        final wide = whole * page;
        final scrolls = wide > room.maxWidth + 0.5;
        final lines = Column(
          children: [
            for (final (i, part) in parts.indexed)
              Padding(
                padding: EdgeInsets.only(top: i == 0 ? 0 : 4),
                child: ClipRRect(
                  borderRadius: BorderRadius.circular(4),
                  child: CustomPaint(
                    size: Size(wide, part.height * page * tall),
                    painter: _Part(image, part),
                  ),
                ),
              ),
          ],
        );
        final sideways = widget.sideways ?? _own;
        return Semantics(
          label: 'The writing on the page, enlarged',
          image: true,
          child: !scrolls
              ? lines
              : ScrollConfiguration(
                  // It can be dragged with the mouse too.
                  behavior: ScrollConfiguration.of(
                    context,
                  ).copyWith(scrollbars: false, dragDevices: PointerDeviceKind.values.toSet()),
                  child: Scrollbar(
                    controller: sideways,
                    thumbVisibility: true, // So that it is plain that there is more.
                    trackVisibility: true,
                    child: SingleChildScrollView(
                      controller: sideways,
                      scrollDirection: Axis.horizontal,
                      padding: const EdgeInsets.only(bottom: 14), // Room for the scroll bar.
                      child: lines,
                    ),
                  ),
                ),
        );
      },
    );
  }
}

class _Part extends CustomPainter {
  _Part(this.image, this.part);
  final ui.Image? image;
  final Rect part;

  @override
  void paint(Canvas canvas, Size size) {
    canvas.drawRect(Offset.zero & size, Paint()..color = const Color(0xFFFFFFFF));
    if (image case final page?) {
      final (w, h) = (page.width.toDouble(), page.height.toDouble());
      canvas.drawImageRect(
        page,
        Rect.fromLTRB(part.left * w, part.top * h, part.right * w, part.bottom * h),
        Offset.zero & size,
        Paint()..filterQuality = FilterQuality.medium,
      );
    }
  }

  @override
  bool shouldRepaint(_Part old) => old.image != image || old.part != part;
}
