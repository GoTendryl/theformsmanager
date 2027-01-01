import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:forms_manager_app/api.dart';
import 'package:forms_manager_app/app.dart';
import 'package:forms_manager_app/diff.dart';
import 'package:forms_manager_app/files.dart';
import 'package:forms_manager_app/models.dart';
import 'package:forms_manager_app/page_view.dart';
import 'package:forms_manager_app/snippet.dart';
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
  final records = <Json>[];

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
    if (parts.last == 'record') {
      final Json sent = jsonDecode(r.body);
      records.add(sent);
      final Map answers = sent['answers'];
      final account = answers['account'] ?? '';
      final text = jsonEncode({
        'form': 'sale',
        'form_code': 'XX:SALE (1/30)',
        'approved': '2027-01-01',
        'rows': [
          {
            'table': 'deals',
            'values': {'account': account, 'ends': null, 'role': answers['role']},
          },
          {
            'table': 'reminders',
            'values': {'due': '2027-05-01'},
            'new_id_of': {'deal_id': 'deals'},
          },
        ],
        'other_values': [
          {'key': 'remarks', 'label': '', 'page': 3, 'value': 'Two dogs', 'text': 'Two dogs'},
        ],
      });
      return ok({
        'text': text,
        'digest': 'digest of $account',
        'errors': [if (account == '') '“Account” needs an answer.'],
        'warnings': ['Stage is a guess.'],
        'questions': [
          {'name': 'account', 'label': 'Account', 'options': []},
          {
            'name': 'role',
            'label': 'Your role',
            'options': [
              {'value': 'seller', 'label': 'Seller'},
              {'value': 'guest', 'label': 'Guest'},
            ],
          },
        ],
      });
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

  testWidgets('shows the client record, and saves only what was shown', (tester) async {
    for (final size in const [Size(1400, 900), Size(390, 800)]) {
      await open(tester, size: size);
      server.items.add({
        'id': 'i0',
        'name': 'deal.pdf',
        'status': 'read',
        'form': 'sale',
        'title': 'Sale agreement',
        'counts': {'check': 0},
        'has_mapping': true,
      });
      await store.start();
      await store.select('i0');
      await settle(tester);
      final wide = size.width > 900;
      final show = wide ? find.text('Client record') : find.byTooltip('Client record');
      expect(show, findsNothing); // Not before the form is approved.
      await store.approveForm(true);
      await settle(tester);
      await tester.tap(show);
      await settle(tester);

      final save = find.widgetWithText(FilledButton, 'Save to a file');
      bool canSave() => tester.widget<FilledButton>(save).onPressed != null;
      expect(find.text('“Account” needs an answer.'), findsOneWidget);
      expect(find.text('Stage is a guess.'), findsOneWidget);
      expect(find.text('(empty)'), findsWidgets);
      expect(find.text('remarks (page 3)'), findsOneWidget);
      expect(find.text('(the id the client gives the new row in deals)'), findsOneWidget);
      expect(canSave(), isFalse);

      await tester.tap(find.text('Guest'));
      await settle(tester);
      await tester.enterText(find.widgetWithText(TextFormField, 'Account'), 'A1');
      await tester.pump();
      expect(canSave(), isFalse); // What is shown is still about the older answer.
      await settle(tester);
      expect(canSave(), isTrue);
      expect(server.records.last['answers'], {'role': 'guest', 'account': 'A1'});
      expect(server.records.every((r) => r['save'] == null), isTrue);
      expect(files.saved, isEmpty);
      tester.view.physicalSize = wide ? const Size(390, 800) : const Size(1400, 900);
      await settle(tester);
      expect(find.text('A1'), findsWidgets); // Still there in a window of another size.
      expect(canSave(), isTrue);

      await tester.ensureVisible(find.text('Show the exact text'));
      await tester.tap(find.text('Show the exact text'));
      await settle(tester);
      expect(find.textContaining('"account":"A1"'), findsOneWidget);

      await tester.tap(save);
      await settle(tester);
      expect(server.records.last['save'], 'digest of A1');
      expect(files.saved.single, endsWith('/api/imports/i0/client-record.json'));
      expect(find.text('Saved.'), findsOneWidget);
      await tester.tap(find.byTooltip('Close'));
      await settle(tester);
      tester.takeException();
      await tester.pumpWidget(const SizedBox());
    }
  });

  testWidgets('values can be checked with the keyboard', (tester) async {
    await open(tester);
    files.next = [file('deal.pdf')];
    await tester.tap(find.text('Choose PDFs'));
    await settle(tester);
    Future<void> press(LogicalKeyboardKey key, [String? character]) async {
      await tester.sendKeyEvent(key, character: character);
      await settle(tester);
    }

    await press(LogicalKeyboardKey.enter);
    expect(server.decisions, isEmpty); // Nothing is chosen yet.
    await press(LogicalKeyboardKey.arrowDown);
    expect(find.byType(Snippet), findsOneWidget);
    await press(LogicalKeyboardKey.digit1, '1');
    expect(server.decisions.last, ['sum', 'correct', '1,250']);
    // On to the choice. It cannot be approved, so Enter opens it instead.
    await press(LogicalKeyboardKey.enter);
    expect(server.decisions, hasLength(1));
    expect(find.widgetWithText(ChoiceChip, 'Dogs'), findsOneWidget);
    await press(LogicalKeyboardKey.escape);
    expect(find.widgetWithText(ChoiceChip, 'Dogs'), findsNothing);
    await press(LogicalKeyboardKey.keyE, 'e');
    await press(LogicalKeyboardKey.digit2, '2');
    await press(LogicalKeyboardKey.enter);
    expect(server.decisions.last, ['pets', 'correct', 'Dogs']);
    await press(LogicalKeyboardKey.enter);
    expect(server.decisions.last, ['outside-0', 'approve', null]);

    await tester.tap(find.text('Filled (5)'));
    await settle(tester);
    await tester.tap(find.text('Ada Lovelace'));
    await settle(tester);
    await press(LogicalKeyboardKey.keyE, 'e');
    final box = find.widgetWithText(TextField, 'What the page says');
    expect(tester.widget<TextField>(box).controller!.text, 'Ada Lovelace');
    await press(LogicalKeyboardKey.digit1, '1'); // Belongs to the text box now.
    expect(server.decisions, hasLength(3));
    await tester.enterText(box, 'Ada King');
    await tester.testTextInput.receiveAction(TextInputAction.done);
    await settle(tester);
    expect(server.decisions.last, ['owner', 'correct', 'Ada King']);
    tester.takeException();
  });

  testWidgets('a change that is not saved is kept, and said', (tester) async {
    await open(tester);
    files.next = [file('deal.pdf'), file('other.pdf')];
    await tester.tap(find.text('Choose PDFs'));
    await settle(tester);
    Future<void> show(String name) async {
      await store.select(store.imports.firstWhere((i) => i.name == name).id);
      await settle(tester);
      await tester.tap(find.text('Filled (5)'));
      await settle(tester);
    }

    await show('deal.pdf');
    await tester.tap(find.text('Ada Lovelace'));
    await settle(tester);
    await tester.tap(find.text('Correct'));
    await settle(tester);
    // Opened but not changed, so there is nothing to keep.
    await tester.tap(find.text('May 1, 2027'));
    await settle(tester);
    expect(find.text('Your change is not saved yet.'), findsNothing);

    final box = find.widgetWithText(TextField, 'What the page says');
    await tester.tap(find.text('Ada Lovelace'));
    await settle(tester);
    await tester.tap(find.text('Correct'));
    await settle(tester);
    await tester.enterText(box, 'Ada King');
    await tester.tap(find.text('May 1, 2027'));
    await settle(tester);
    expect(find.text('Your change is not saved yet.'), findsOneWidget);
    await show('other.pdf');
    expect(find.text('Your change is not saved yet.'), findsNothing);
    await show('deal.pdf');
    expect(store.unsaved(store.open!), 1);
    await tester.tap(find.text('Ada Lovelace'));
    await settle(tester);
    expect(tester.widget<TextField>(box).controller!.text, 'Ada King');
    await tester.tap(find.text('Cancel'));
    await settle(tester);
    expect(store.unsaved(store.open!), 0);
    expect(server.decisions, isEmpty);
    tester.takeException();
  });

  test('differences between two readings are found', () {
    String marked(String a, String b) =>
        [for (final i in differences(a, b).toList()..sort()) a[i]].join();
    expect(marked('5.105', '5,105'), '.');
    expect(marked('287. (2). 5', '287, (2), 5'), '..');
    expect(marked('Ada Lovelace', 'Ada Lovelace'), '');
    expect(marked('1l0', '110'), 'l');
    expect(marked('ab', 'axb'), ''); // The other one has more. It is marked there.
    expect(marked('axb', 'ab'), 'x');
    expect(marked('', 'a'), '');
    expect(differences('a' * 900, 'b' * 900), hasLength(900));
  });

  test('what is shown enlarged covers all of the writing', () {
    Entry entry(List<List<double>> boxes) => Entry.value({
      ...value('v', raw: 'x'),
      'lines': [
        for (final b in boxes) {'page': 1, 'status': 'read', 'bbox': b},
      ],
    });
    // A short blank gets some of its surroundings, and stays on the page.
    expect(
      cuts(
        entry([
          [0.95, 0.1, 0.99, 0.12],
        ]),
      ).single,
      within(distance: 1e-9, from: const Rect.fromLTRB(0.74, 0.093, 1, 0.127)),
    );
    // One that is not at the edge begins at the left.
    expect(
      cuts(
        entry([
          [0.3, 0.1, 0.4, 0.12],
        ]),
      ).single,
      within(distance: 1e-9, from: const Rect.fromLTRB(0.29, 0.093, 0.55, 0.127)),
    );
    // A long line stays in one piece.
    expect(
      cuts(
        entry([
          [0.1, 0.1, 0.9, 0.12],
        ]),
      ).single,
      within(distance: 1e-9, from: const Rect.fromLTRB(0.09, 0.093, 0.91, 0.127)),
    );
    // Many lines are shown as one block.
    final block = cuts(
      entry([
        for (var i = 0; i < 5; i++) [0.1, 0.1 + i * 0.02, 0.9, 0.12 + i * 0.02],
      ]),
    );
    expect((block.single.top < 0.1, block.single.bottom > 0.2), (true, true));
  });

  testWidgets('a long line is shown in one piece, and can be moved along', (tester) async {
    final sideways = ScrollController();
    addTearDown(sideways.dispose);
    Future<void> show(List<double> box) => tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: Align(
            alignment: Alignment.topLeft,
            child: SizedBox(
              width: 400,
              child: Snippet(
                key: UniqueKey(),
                Entry.value({
                  ...value('v', raw: 'x'),
                  'lines': [
                    {'page': 1, 'status': 'read', 'bbox': box},
                  ],
                }),
                'http://127.0.0.1/page.jpg',
                sideways: sideways,
              ),
            ),
          ),
        ),
      ),
    );
    await show([0.1, 0.1, 0.9, 0.12]);
    expect(sideways.position.pixels, 0); // From its beginning, with the rest to scroll to.
    expect(sideways.position.maxScrollExtent, closeTo(400 * 0.82 / 0.5 - 400, 0.01));
    expect(find.byType(Scrollbar), findsOneWidget);
    await show([0.1, 0.1, 0.3, 0.12]);
    expect(sideways.hasClients, false); // All of it is seen at once.
    tester.takeException(); // There are no pictures in a test.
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
