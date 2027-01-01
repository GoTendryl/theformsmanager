/// What the server sends, and how it is put into words.
library;

import 'dart:convert';

typedef Json = Map<String, dynamic>;

/// Left, top, right and bottom, as fractions of the page.
typedef Box = ({double left, double top, double right, double bottom});

Box? _box(Object? data) {
  if (data is! List || data.length != 4) return null;
  final v = [for (final n in data) (n as num).toDouble()];
  return (left: v[0], top: v[1], right: v[2], bottom: v[3]);
}

class FormChoice {
  FormChoice(Json j) : name = j['name'], title = j['title'];
  final String name;
  final String title;
}

enum ImportStatus { working, read, chooseForm, failed }

class Import {
  Import(Json j)
    : id = j['id'],
      name = j['name'],
      form = j['form'],
      title = j['title'],
      error = j['error'],
      toCheck = j['counts']?['check'] ?? 0,
      approved = j['approved'] != null,
      hasMapping = j['has_mapping'] == true,
      status = switch (j['status']) {
        'read' => ImportStatus.read,
        'choose_form' => ImportStatus.chooseForm,
        'failed' => ImportStatus.failed,
        _ => ImportStatus.working,
      },
      result = j['result'] == null ? null : Result(j['result']);

  final String id;
  final String name;
  final String? form;
  final String? title;
  final String? error;
  final int toCheck;

  /// Approved as a whole, so nothing in it can be changed until it is reopened.
  final bool approved;

  /// Whether a client's record can be made from this form.
  final bool hasMapping;
  final ImportStatus status;

  /// Only there when one import is asked for, and only once it has been read.
  final Result? result;

  String get statusText => switch (status) {
    ImportStatus.working => 'Reading…',
    ImportStatus.chooseForm => 'Choose the form',
    ImportStatus.failed => 'Could not be read',
    ImportStatus.read when approved => 'Approved',
    ImportStatus.read => toCheck == 0 ? 'Ready to approve' : '$toCheck to check',
  };

  String get errorText => error == 'not_a_readable_pdf'
      ? 'The PDF is damaged or locked with a password.'
      : 'Something went wrong while reading this file (${error ?? 'unknown'}).';
}

/// Something a person has to say, as it is not on the form.
class ClientQuestion {
  ClientQuestion(Json j)
    : name = j['name'],
      label = j['label'],
      options = [for (final Json o in j['options']) (value: o['value'], label: o['label'])];
  final String name;
  final String label;

  /// Empty if the answer is typed.
  final List<({String value, String label})> options;
}

typedef Part = ({String title, List<({String name, String value})> lines});

/// What would go to the client. [parts] is made from [text], so the two cannot differ.
class ClientRecord {
  ClientRecord(Json j)
    : text = j['text'],
      digest = j['digest'],
      errors = (j['errors'] as List).cast<String>(),
      warnings = (j['warnings'] as List).cast<String>(),
      questions = [for (final q in j['questions']) ClientQuestion(q)],
      parts = j['text'] == null ? const [] : _parts(jsonDecode(j['text']));

  /// The exact text of the record, or null if none could be made.
  final String? text;
  final String? digest;

  /// With any of these, the record cannot be used.
  final List<String> errors;
  final List<String> warnings;
  final List<ClientQuestion> questions;
  final List<Part> parts;

  static List<Part> _parts(Json record) => [
    for (final Json row in record['rows'])
      (
        title: 'New row in ${row['table']}',
        lines: [
          for (final MapEntry(:key, :value) in (row['values'] as Json).entries)
            (name: key, value: value == null ? '(empty)' : '$value'),
          for (final MapEntry(:key, :value) in (row['new_id_of'] as Json? ?? const {}).entries)
            (name: key, value: "(the id the client gives the new row in $value)"),
        ],
      ),
    (
      title: 'Values without a column of their own',
      lines: [
        for (final Json v in record['other_values'])
          (
            name: '${v['label'] == '' ? v['key'] : v['label']} (page ${v['page']})',
            value: '${v['text']}',
          ),
      ],
    ),
    (
      title: 'About the form',
      lines: [
        for (final key in ['form', 'form_code', 'approved'])
          (name: key, value: '${record[key] ?? '(empty)'}'),
      ],
    ),
  ];
}

class Result {
  Result(Json j)
    : pageCount = (j['pages'] as List).length,
      notices = _notices(j),
      entries = [
        for (final v in j['values']) Entry.value(v),
        for (final (i, u) in (j['unmapped'] as List).indexed) Entry.outside(u, i),
      ];

  final int pageCount;
  final List<String> notices;
  final List<Entry> entries;

  static List<String> _notices(Json j) {
    final missing = (j['missing_pages'] as List).cast<int>();
    final problems = (j['form']['problems'] as List).cast<String>();
    // The same remark about many pages is made once.
    final pages = <String, List<int>>{};
    for (final Json p in j['pages']) {
      final codes = p['status'] == 'read' ? p['problems'] as List : [p['status']];
      for (final String code in codes) {
        // Each of these is in the list already.
        if (code == 'writing_outside_blanks') continue;
        pages.putIfAbsent(explain(code), () => []).add(p['page']);
      }
    }
    return [
      if (missing.isNotEmpty)
        '${missing.length == 1 ? 'Form page' : 'Form pages'} ${missing.join(', ')} '
            '${missing.length == 1 ? 'is' : 'are'} missing from this copy, or could not be used.',
      if (problems.contains('pages_out_of_order')) 'The pages are not in order.',
      for (final MapEntry(:key, :value) in pages.entries) '${_pages(value)}: $key',
    ];
  }
}

/// "Page 3", or "Pages 1–4, 7".
String _pages(List<int> numbers) {
  final runs = <(int, int)>[];
  for (final n in numbers) {
    if (runs.isNotEmpty && runs.last.$2 == n - 1) {
      runs.last = (runs.last.$1, n);
    } else {
      runs.add((n, n));
    }
  }
  final text = [for (final (a, b) in runs) a == b ? '$a' : '$a–$b'].join(', ');
  return '${numbers.length == 1 ? 'Page' : 'Pages'} $text';
}

/// What kind of answer a blank takes.
enum Answer { text, one, any, none }

enum Review { none, approved, corrected }

/// One thing to show in the list: a blank and what it holds, or writing outside every blank.
class Entry {
  Entry.value(Json j)
    : id = j['id'],
      label = _orElse(j['label'], j['key']),
      text = _text(j),
      converted = j['kind'] == 'text' && j['value'] != null && j['value'] != j['raw']
          ? '${j['value']}'
          : null,
      page = j['page'],
      formPage = j['form_page'],
      boxes = _boxes(j),
      empty = j['status'] == 'empty',
      pageMissing = j['status'] == 'page_missing',
      answer = switch (j['kind']) {
        'text' => Answer.text,
        'choice' when j['choose'] == 'any' => Answer.any,
        _ => Answer.one,
      },
      options = switch (j['kind']) {
        'choice' => [
          for (final Json o in j['options'])
            (value: o['key'], label: _orElse(o['label'], o['key'])),
          if (j['choose'] == 'one') (value: null, label: 'None of them'),
        ],
        'checkbox' => const [(value: true, label: 'Checked'), (value: false, label: 'Not checked')],
        'signature' => const [
          (value: 'present', label: 'Signed'),
          (value: 'absent', label: 'Not signed'),
        ],
        _ => const [],
      },
      current = switch (j['kind']) {
        'choice' => {...(j['raw'] as List)},
        'text' => {j['raw']},
        _ => {j['value']},
      },
      canApprove = j['status'] == 'read' || j['status'] == 'empty',
      review = _review(j['review']),
      readAs = j['read_as'] == null ? null : _text({...j, ...j['read_as']}) ?? 'nothing',
      suggestions = (j['suggestions'] as List? ?? const []).cast<String>(),
      onlyText = j['kind'] == 'text' && j['raw'] != null && j['value'] == null,
      problems = [
        if (j['status'] == 'unreadable' && (j['problems'] as List).isEmpty) 'unreadable',
        ...(j['problems'] as List).cast<String>(),
      ].map(explain).toList();

  Entry.outside(Json j, int index)
    : id = 'outside-$index',
      label = 'Writing outside the blanks',
      text = _orElse(j['text'], 'A mark or picture'),
      converted = null,
      page = j['page'],
      formPage = null,
      boxes = [?_box(j['bbox'])],
      empty = false,
      pageMissing = false,
      answer = Answer.none,
      options = const [],
      current = const {},
      canApprove = true,
      review = _review(j['review']),
      readAs = null,
      suggestions = const [],
      onlyText = false,
      problems = const ['It may change what the form says.'];

  final String id;
  final String label;

  /// What was written, or null if there is nothing to show.
  final String? text;

  /// The date or amount this was understood as, if it looks different from [text].
  final String? converted;
  final int? page;
  final int? formPage;
  final List<Box> boxes;
  final bool empty;
  final bool pageMissing;
  final Answer answer;

  /// What can be chosen, for anything but text.
  final List<({Object? value, String label})> options;

  /// The answer now: the text, or the values of the chosen options.
  final Set<Object?> current;

  /// False if nothing was read that could be approved.
  final bool canApprove;
  final Review review;

  /// What the reader made of it, if that was corrected.
  final String? readAs;
  final List<String> suggestions;

  /// The text could not be turned into the date or number this blank asks for.
  final bool onlyText;
  final List<String> problems;

  bool get toCheck => review == Review.none && problems.isNotEmpty && !pageMissing;

  static Review _review(Object? data) => switch (data) {
    {'action': 'corrected'} => Review.corrected,
    {'action': 'approved'} => Review.approved,
    _ => Review.none,
  };

  bool matches(String query) {
    final q = query.trim().toLowerCase();
    return '$label ${text ?? ''} ${converted ?? ''}'.toLowerCase().contains(q);
  }

  static String _orElse(Object? text, String other) =>
      text is String && text.trim().isNotEmpty ? text : other;

  static String? _text(Json j) => switch (j['kind']) {
    'choice' => switch ([
      for (final Json o in j['options'])
        if (o['marked'] == true) _orElse(o['label'], o['key']),
    ]) {
      [] => null,
      final marked => marked.join(', '),
    },
    'checkbox' => j['value'] == true ? 'Checked' : null,
    'signature' => j['value'] == 'present' ? 'Signed' : null,
    _ when j['status'] == 'conflict' && j['candidates'] != null => [
      for (final Json c in j['candidates']) c['raw'] ?? '(empty)',
    ].join('  /  '),
    _ => j['raw'] == '' ? null : j['raw'],
  };

  static List<Box> _boxes(Json j) {
    if (j['kind'] == 'choice') {
      final options = (j['options'] as List).cast<Json>();
      final marked = [
        for (final o in options)
          if (o['marked'] != false) ?_box(o['bbox']),
      ];
      return marked.isNotEmpty ? marked : [for (final o in options) ?_box(o['bbox'])];
    }
    final lines = [
      for (final Json line in j['lines'] ?? const [])
        if (line['page'] == j['page'] && line['status'] != 'empty') ?_box(line['bbox']),
    ];
    return lines.isNotEmpty ? lines : [?_box(j['bbox'])];
  }
}

/// Problem codes from the reader, in plain words.
String explain(String code) => switch (code) {
  'readings_differ' => 'Read differently each time.',
  'low_confidence' => 'Hard to read.',
  'lookalike_characters' => 'May confuse letters and digits, such as l and 1.',
  'spacing_unsure' => 'A space may be missing.',
  'dot_or_comma_unsure' => 'A full stop may be a comma, or the other way round.',
  'text_not_visible' => 'The file holds text here that cannot be seen on the page.',
  'runs_past_blank' => 'The text runs past the end of its blank.',
  'runs_into_another_blank' => 'The text runs into another blank.',
  'line_left_empty' => 'A line in the middle was left empty.',
  'map_joins_separate_blanks' => 'The map joins two separate blanks here.',
  'struck_through' => 'Struck through.',
  'faint_mark' || 'faint_marks' => 'There is a faint mark that may or may not count.',
  'mark_beside_box' => 'There is a mark beside the boxes.',
  'more_than_one_marked' => 'More than one box is marked, but only one is allowed.',
  'copies_differ' => 'This page is in the file twice, and the two copies differ.',
  'other_marks' => 'There are other marks here.',
  'unreadable' => 'Something is written here, but it could not be read.',
  'not_a_date' => 'This does not look like a date.',
  'not_a_number' || 'not_a_money' || 'not_a_percent' => 'This does not look like a number.',
  'revision_not_confirmed' => 'The form version in the footer could not be read.',
  'low_resolution' => 'The scan is coarse. Scan at 200 dpi or more if you can.',
  'print_differs' => "Some of the form's own print is missing or different.",
  'repeated_page' => 'This page is in the file more than once.',
  'other_revision' => 'Not used, as it is another version of this form.',
  'other_form' => 'Not used, as it belongs to another form.',
  'cannot_be_aligned' => 'Not used, as it could not be lined up with the form.',
  'not_recognised' => 'Not used, as it does not match any page of this form.',
  _ => '${code[0].toUpperCase()}${code.substring(1).replaceAll('_', ' ')}.',
};
