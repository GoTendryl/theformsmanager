import 'package:flutter/material.dart';

import 'widgets.dart';

/// The places in [a] that are not the same in [b].
Set<int> differences(String a, String b) {
  var start = 0, endA = a.length, endB = b.length;
  while (start < endA && start < endB && a[start] == b[start]) {
    start++;
  }
  while (endA > start && endB > start && a[endA - 1] == b[endB - 1]) {
    endA--;
    endB--;
  }
  final n = endA - start, m = endB - start;
  if (n * m > 250000) return {for (var i = start; i < endA; i++) i}; // Too long to look closer.
  // The longest text both have in common, counted from the end.
  final common = List.generate(n + 1, (_) => List.filled(m + 1, 0));
  for (var i = n - 1; i >= 0; i--) {
    for (var j = m - 1; j >= 0; j--) {
      common[i][j] = a[start + i] == b[start + j]
          ? common[i + 1][j + 1] + 1
          : common[i + 1][j] > common[i][j + 1]
          ? common[i + 1][j]
          : common[i][j + 1];
    }
  }
  final out = <int>{};
  for (var i = 0, j = 0; i < n;) {
    if (j < m && a[start + i] == b[start + j]) {
      i++;
      j++;
    } else if (j < m && common[i][j + 1] >= common[i + 1][j]) {
      j++;
    } else {
      out.add(start + i++);
    }
  }
  return out;
}

/// Text with every place marked where it differs from one of the others.
class DiffText extends StatelessWidget {
  const DiffText(this.text, this.others, {super.key, this.before = '', this.style});
  final String text;
  final List<String> others;

  /// Put in front, and never marked.
  final String before;
  final TextStyle? style;

  @override
  Widget build(BuildContext context) {
    final marked = {for (final other in others) ...differences(text, other)};
    final mark = TextStyle(
      backgroundColor: checkColor(context).withValues(alpha: 0.35),
      color: Theme.of(context).colorScheme.onSurface,
      fontWeight: FontWeight.w900,
    );
    final spans = <TextSpan>[TextSpan(text: before)];
    for (var i = 0; i < text.length;) {
      var end = i + 1;
      while (end < text.length && marked.contains(end) == marked.contains(i)) {
        end++;
      }
      spans.add(TextSpan(text: text.substring(i, end), style: marked.contains(i) ? mark : null));
      i = end;
    }
    return Text.rich(TextSpan(children: spans), style: style);
  }
}
