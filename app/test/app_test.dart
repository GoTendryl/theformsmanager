import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:forms_manager_app/api.dart';
import 'package:forms_manager_app/app.dart';
import 'package:forms_manager_app/files.dart';
import 'package:forms_manager_app/models.dart';
import 'package:forms_manager_app/page_view.dart';
import 'package:forms_manager_app/store.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

class FakeFiles implements Files {
  final drops = StreamController<List<PickedFile>>.broadcast();
  final drags = StreamController<bool>.broadcast();
  List<PickedFile> next = [];
  final saved = <String>[];

  @override
  Stream<List<PickedFile>> get dropped => drops.stream;
  @override
  Stream<bool> get dragging => drags.stream;
  @override
  Future<List<PickedFile>> pick() async => next;
  @override
  void save(String url) => saved.add(url);
}

Json value(
  String id, {
  String? raw,
  Object? value,
  String status = 'read',
  List problems = const [],
}) => {
  'id': id,
  'key': id,
  'label': 'Label of $id',
  'kind': 'text',
  'status': status,
  'raw': raw,
  'value': value ?? raw,
  'page': 1,
  'form_page': 1,
  'bbox': [0.1, 0.1, 0.4, 0.12],
  'problems': problems,
};

final result = {
  'form': {
    'problems': ['pages_missing'],
  },
  'pages': [
    {'page': 1, 'status': 'read', 'problems': []},
  ],
  'missing_pages': [2],
  'values': [
    value('owner', raw: 'Ada Lovelace'),
    value('dated', raw: 'May 1, 2027', value: '2027-05-01'),
    {
      ...value('sum', raw: '1.250', problems: ['dot_or_comma_unsure']),
      'suggestions': ['1,250'],
    },
    {
      ...value('pets', status: 'conflict', problems: ['more_than_one_marked']),
      'kind': 'choice',
      'choose': 'one',
      'raw': ['Cats', 'Dogs'],
      'options': [
        for (final p in ['Cats', 'Dogs'])
          {
            'key': p,
            'label': p,
            'marked': true,
            'bbox': [0.1, 0.3, 0.2, 0.32],
          },
      ],
    },
    value('fee', status: 'empty'),
  ],
  'unmapped': [
    {
      'page': 1,
      'text': 'See rider',
      'bbox': [0.5, 0.5, 0.6, 0.52],
    },
  ],
};

/// Behaves like the real server, for files whose name says what should happen to them.
class FakeServer {
  final items = <Json>[];
  final forms = <String>[];

  late final client = MockClient((r) async {
    if (r.headers['X-Forms-Manager'] != '1') return http.Response('{}', 403);
    http.Response ok(Object data) => http.Response.bytes(utf8.encode(jsonEncode(data)), 200);
    final parts = r.url.pathSegments.skip(1).toList();
    if (parts[0] == 'forms') {
      return ok([
        {'name': 'lease', 'title': 'Lease agreement'},
        {'name': 'sale', 'title': 'Sale agreement'},
      ]);
    }
    if (r.method == 'POST' && parts.length == 1) {
      final name = r.url.queryParameters['name']!;
      if (!name.endsWith('.pdf')) return http.Response('{}', 415);
      final known = !name.startsWith('unknown');
      items.insert(0, {
        'id': 'i${items.length}',
        'name': name,
        'status': known ? 'read' : 'choose_form',
        'form': known ? 'sale' : null,
        'title': known ? 'Sale agreement' : null,
        'counts': known ? {'check': 3} : null,
      });
      return ok(items.first);
    }
    if (parts.length == 1) return ok(items);
    final item = items.firstWhere((i) => i['id'] == parts[1]);
    if (r.method == 'DELETE') {
      items.remove(item);
      return ok({});
    }
    if (parts.last == 'approval') {
      item['approved'] = jsonDecode(r.body)['approved'] ? '2027-01-01' : null;
      return ok({...item, 'result': _reviewed(item)});
    }
    if (parts.last == 'review') {
      if (refuse) return http.Response('{"error": "reading_changed"}', 409);
      final Json sent = jsonDecode(r.body);
      decisions.add([sent['value'], sent['action'], sent['answer']]);
      sent['action'] == 'undo' ? reviews.remove(sent['value']) : reviews[sent['value']] = sent;
      item['counts'] = {'check': 3 - reviews.length};
      return ok({...item, 'result': _reviewed(item)});
    }
    if (parts.last == 'form') {
      forms.add(jsonDecode(r.body)['form']);
      item.addAll({'status': 'read', 'form': 'lease', 'title': 'Lease agreement'});
      return ok(item);
    }
    return ok(item['status'] == 'read' ? {...item, 'result': _reviewed(item)} : item);
  });

  bool refuse = false;
  final reviews = <String, Json>{};
  final decisions = <List<Object?>>[];

  Json _reviewed(Json item) {
    final Json out = jsonDecode(jsonEncode(result));
    for (final Json v in [...out['values'], ...out['unmapped']]) {
      final sent = reviews[v['id'] ?? 'outside-0'];
      if (sent == null) continue;
      v['review'] = {'action': sent['action'] == 'correct' ? 'corrected' : 'approved'};
      if (sent['action'] != 'correct') continue;
      if (v['kind'] == 'choice') {
        v['read_as'] = {'options': v['options'], 'raw': v['raw']};
        v['options'] = [
          for (final o in v['options']) {...o, 'marked': o['key'] == sent['answer']},
        ];
      } else {
        v['read_as'] = {'raw': v['raw'], 'value': v['value']};
        v['raw'] = v['value'] = sent['answer'];
      }
    }
    return out;
  }
}

void main() {
  late FakeServer server;
  late FakeFiles files;
  late Store store;

  Future<void> open(WidgetTester tester, {Size size = const Size(1400, 900)}) async {
    tester.view.physicalSize = size;
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    server = FakeServer();
    files = FakeFiles();
    store = Store(Api(server.client), files);
    await tester.pumpWidget(FormsApp(store));
    await store.start();
    await tester.pump();
  }

  PickedFile file(String name) => PickedFile(name, () async => Uint8List(4));

  /// Pages are still loading in the background, so waiting for everything to settle would not end.
  Future<void> settle(WidgetTester tester) async {
    for (var i = 0; i < 8; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
  }

  testWidgets('shows what needs a look first, and the rest on request', (tester) async {
    await open(tester);
    expect(find.text('Drop completed forms here'), findsOneWidget);
    files.next = [file('deal.pdf')];
    await tester.tap(find.text('Choose PDFs'));
    await settle(tester);

    expect(find.text('Sale agreement'), findsNWidgets(2)); // In the list and as the heading.
    expect(find.text('To check (3)'), findsOneWidget);
    expect(find.text('1.250'), findsOneWidget);
    expect(find.text('See rider'), findsOneWidget);
    expect(find.text('Ada Lovelace'), findsNothing);
    expect(find.textContaining('Form page 2 is missing'), findsOneWidget);

    await tester.tap(find.text('Filled (5)'));
    await settle(tester);
    expect(find.text('Ada Lovelace'), findsOneWidget);
    expect(find.text('Understood as 2027-05-01'), findsOneWidget);
    await tester.enterText(find.byType(TextField), 'ada');
    await settle(tester);
    expect(find.text('May 1, 2027'), findsNothing);

    await tester.tap(find.byTooltip('Save a draft as JSON'));
    expect(files.saved.single, endsWith('/api/imports/i0/values.json'));
    tester.takeException(); // Pictures cannot be fetched in a test.
  });

  testWidgets('dropped files are imported, and one bad file does not stop the others', (
    tester,
  ) async {
    await open(tester);
    files.drags.add(true);
    await settle(tester);
    expect(find.text('Let go to import'), findsOneWidget);
    files.drags.add(false);
    files.drops.add([file('a.pdf'), file('notes.txt'), file('b.pdf')]);
    await settle(tester);
    expect(find.text('Let go to import'), findsNothing);
    expect(server.items.map((i) => i['name']), ['b.pdf', 'a.pdf']);
    expect(find.text('notes.txt: It is not a PDF.'), findsOneWidget);
    expect(find.text('Drop completed forms here'), findsOneWidget);
  });

  testWidgets('asks which form it is when it was not recognised', (tester) async {
    await open(tester);
    files.next = [file('unknown.pdf')];
    await tester.tap(find.text('Choose PDFs'));
    await settle(tester);
    expect(find.text('Which form is this? It was not recognised.'), findsOneWidget);
    await tester.enterText(find.byType(TextField), 'lease');
    await settle(tester);
    expect(find.text('Sale agreement'), findsNothing);
    await tester.tap(find.text('Lease agreement'));
    await settle(tester);
    expect(server.forms, ['lease']);
    expect(find.text('To check (3)'), findsOneWidget);
    tester.takeException();
  });

  testWidgets('deletes only after asking', (tester) async {
    await open(tester);
    files.next = [file('deal.pdf')];
    await tester.tap(find.text('Choose PDFs'));
    await settle(tester);
    await tester.tap(find.byTooltip('Delete this import'));
    await settle(tester);
    await tester.tap(find.text('Cancel'));
    await settle(tester);
    expect(server.items, hasLength(1));
    await tester.tap(find.byTooltip('Delete this import'));
    await settle(tester);
    await tester.tap(find.text('Delete'));
    await settle(tester);
    expect(server.items, isEmpty);
    expect(find.text('Drop completed forms here'), findsOneWidget);
    tester.takeException();
  });

  testWidgets('goes through the values to check, then approves the form', (tester) async {
    await open(tester);
    files.next = [file('deal.pdf')];
    await tester.tap(find.text('Choose PDFs'));
    await settle(tester);
    Finder button(String text) => find.widgetWithText(FilledButton, text);
    expect(tester.widget<FilledButton>(button('Approve form')).onPressed, isNull);

    await tester.tap(find.text('1.250'));
    await settle(tester);
    await tester.tap(find.text('Change to  1,250'));
    await settle(tester);
    expect(server.decisions.last, ['sum', 'correct', '1,250']);
    expect(find.text('To check (2)'), findsOneWidget);

    // It has gone on to the next one, where nothing can be approved as it stands.
    expect(button('Approve'), findsNothing);
    await tester.tap(find.text('Correct'));
    await settle(tester);
    expect(tester.widget<FilledButton>(button('Save')).onPressed, isNull);
    await tester.tap(find.widgetWithText(ChoiceChip, 'Dogs'));
    await settle(tester);
    await tester.tap(button('Save'));
    await settle(tester);
    expect(server.decisions.last, ['pets', 'correct', 'Dogs']);

    await tester.tap(button('Ignore'));
    await settle(tester);
    expect(server.decisions.last, ['outside-0', 'approve', null]);
    expect(find.text('Nothing left to check. You can approve the form.'), findsOneWidget);

    await tester.tap(find.text('Reviewed (3)'));
    await settle(tester);
    expect(find.text('It was read as: 1.250'), findsOneWidget);
    expect(find.text('It was read as: Cats, Dogs'), findsOneWidget);

    await tester.tap(button('Approve form'));
    await settle(tester);
    expect(find.textContaining('Form page 2 is missing'), findsNWidgets(2)); // Said again here.
    await tester.tap(button('Approve'));
    await settle(tester);
    expect(find.text('Approved'), findsWidgets);
    await tester.tap(find.text('1,250'));
    await settle(tester);
    expect(find.text('Undo'), findsNothing); // Locked.
    await tester.tap(find.text('Reopen'));
    await settle(tester);
    await tester.tap(find.text('Undo'));
    await settle(tester);
    expect(find.text('To check (1)'), findsOneWidget);
    tester.takeException();
  });

  testWidgets('a value that was not marked can be corrected by typing', (tester) async {
    await open(tester);
    files.next = [file('deal.pdf')];
    await tester.tap(find.text('Choose PDFs'));
    await settle(tester);
    await tester.tap(find.text('Filled (5)'));
    await settle(tester);
    await tester.tap(find.text('Ada Lovelace'));
    await settle(tester);
    expect(find.text('Approve'), findsNothing);
    await tester.tap(find.text('Correct'));
    await settle(tester);
    final box = find.widgetWithText(TextField, 'What the page says');
    expect(tester.widget<TextField>(box).controller!.text, 'Ada Lovelace');
    await tester.enterText(box, 'Ada King');
    server.refuse = true;
    await tester.tap(find.text('Save'));
    await settle(tester);
    expect(find.textContaining('was read again in the meantime'), findsOneWidget);
    expect(tester.widget<TextField>(box).controller!.text, 'Ada King'); // Not lost.
    server.refuse = false;
    await tester.testTextInput.receiveAction(TextInputAction.done);
    await settle(tester);
    expect(server.decisions, [
      ['owner', 'correct', 'Ada King'],
    ]);
    expect(find.text('Ada King'), findsOneWidget);
    expect(find.text('It was read as: Ada Lovelace'), findsOneWidget);
    tester.takeException();
  });

  testWidgets('a value chosen on the page is brought into the list', (tester) async {
    await open(tester);
    files.next = [file('deal.pdf')];
    await tester.tap(find.text('Choose PDFs'));
    await settle(tester);
    await tester.enterText(find.byType(TextField), '1.250');
    await settle(tester);
    expect(find.text('Ada Lovelace'), findsNothing);
    final pane = tester.widget<PagePane>(find.byType(PagePane));
    pane.onSelect(pane.entries.firstWhere((e) => e.id == 'owner'));
    await settle(tester);
    expect(find.text('Ada Lovelace'), findsOneWidget);
    expect(find.text('Correct'), findsOneWidget); // It is open.
    tester.takeException();
  });

  testWidgets('works in a narrow window', (tester) async {
    await open(tester, size: const Size(390, 800));
    files.next = [file('deal.pdf')];
    await tester.tap(find.text('Choose PDFs'));
    await settle(tester);
    expect(find.text('1.250'), findsOneWidget);
    await tester.tap(find.text('1.250')); // Goes to the page it is on.
    await settle(tester);
    expect(find.text('Page 1 of 1'), findsOneWidget);
    await tester.tap(find.text('Approve')); // The value is shown under its page.
    await settle(tester);
    expect(server.decisions.single, ['sum', 'approve', null]);
    await tester.tap(find.byTooltip('Back'));
    await settle(tester);
    expect(find.text('Import PDFs'), findsOneWidget);
    tester.takeException();
  });

  test('a remark about many pages is made once', () {
    final r = Result({
      ...result,
      'missing_pages': [],
      'pages': [
        for (final n in [1, 2, 3, 5])
          {
            'page': n,
            'status': 'read',
            'problems': ['low_resolution', 'writing_outside_blanks'],
          },
        {'page': 6, 'status': 'other_form', 'problems': []},
      ],
    });
    expect(r.notices, [
      startsWith('Pages 1–3, 5: The scan is coarse.'),
      startsWith('Page 6: Not used'),
    ]);
  });

  test('every filled line is marked, and copies that differ show both readings', () {
    Json line(double top, String status) => {
      'page': 1,
      'status': status,
      'bbox': [0.1, top, 0.9, top + 0.02],
    };
    final entry = Entry.value({
      ...value('remarks', status: 'conflict', problems: ['copies_differ']),
      'lines': [line(0.1, 'read'), line(0.2, 'read'), line(0.3, 'empty')],
      'candidates': [
        {'raw': 'yes'},
        {'raw': null},
      ],
    });
    expect(entry.boxes, hasLength(2));
    expect(entry.text, 'yes  /  (empty)');
  });

  test('a choice shows the labels of its marked boxes', () {
    Json option(String label, bool? marked) => {
      'key': label,
      'label': label,
      'marked': marked,
      'bbox': [0.1, 0.1, 0.2, 0.2],
    };
    final entry = Entry.value({
      ...value('pets', status: 'conflict', problems: ['more_than_one_marked']),
      'kind': 'choice',
      'raw': ['Cats', 'Dogs'],
      'options': [option('Cats', true), option('Dogs', true), option('None', false)],
    });
    expect(entry.text, 'Cats, Dogs');
    expect(entry.boxes, hasLength(2));
    expect(entry.toCheck, isTrue);
  });
}
