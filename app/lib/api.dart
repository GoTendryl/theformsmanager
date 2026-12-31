import 'dart:convert';
import 'dart:typed_data';

import 'package:http/http.dart' as http;

import 'models.dart';

/// Something the user should be told.
class ApiError implements Exception {
  ApiError(this.message);
  final String message;
}

/// The server on this computer, which also serves this app.
class Api {
  Api([http.Client? client]) : _client = client ?? http.Client();

  final http.Client _client;
  static const _ours = {'X-Forms-Manager': '1'};

  Uri _uri(String path, [Map<String, String>? query]) =>
      Uri.base.resolveUri(Uri(path: '/api/$path', queryParameters: query));

  String pageUrl(String id, int page) => _uri('imports/$id/pages/$page').toString();
  String valuesUrl(String id) => _uri('imports/$id/values.json').toString();

  Future<List<FormChoice>> forms() async => [
    for (final j in await _send('GET', _uri('forms'))) FormChoice(j),
  ];

  Future<List<Import>> imports() async => [
    for (final j in await _send('GET', _uri('imports'))) Import(j),
  ];

  Future<Import> import(String id) async => Import(await _send('GET', _uri('imports/$id')));

  Future<Import> add(String name, Uint8List pdf) async =>
      Import(await _send('POST', _uri('imports', {'name': name}), pdf));

  Future<Import> readAs(String id, String form) => _post('imports/$id/form', {'form': form});

  /// [action] is approve, correct or undo. The form is sent along so that a decision about an older
  /// reading is refused.
  Future<Import> review(Import item, String value, String action, [Object? answer]) => _post(
    'imports/${item.id}/review',
    {'form': item.form, 'value': value, 'action': action, 'answer': answer},
  );

  Future<Import> approve(Import item, bool approved) =>
      _post('imports/${item.id}/approval', {'form': item.form, 'approved': approved});

  Future<Import> _post(String path, Json data) async =>
      Import(await _send('POST', _uri(path), utf8.encode(jsonEncode(data))));

  Future<void> delete(String id) => _send('DELETE', _uri('imports/$id'));

  static String _refusal(http.Response answer) {
    final why = switch (jsonDecode(answer.body)) {
      {'error': final String code} => code,
      _ => '',
    };
    return switch (why) {
      'still_reading' => 'It is still being read. Try again in a moment.',
      'not_all_checked' => 'Some values still need checking.',
      'needs_an_answer' => 'Nothing was read here, so it needs an answer.',
      'reading_changed' => 'This form was read again in the meantime. Open it again.',
      'already_approved' => 'This form is approved. Reopen it to change anything.',
      'too_long' => 'That text is too long.',
      _ => 'The reader did not accept that ($why).',
    };
  }

  Future<dynamic> _send(String method, Uri uri, [Uint8List? body]) async {
    final request = http.Request(method, uri)..headers.addAll(_ours);
    if (body != null) request.bodyBytes = body;
    final http.Response answer;
    try {
      answer = await http.Response.fromStream(await _client.send(request));
    } on http.ClientException {
      throw ApiError('The reader is not answering. Is "forms serve" still running?');
    }
    if (answer.statusCode < 300) return jsonDecode(utf8.decode(answer.bodyBytes));
    throw ApiError(switch (answer.statusCode) {
      404 => 'It is no longer there.',
      409 => _refusal(answer),
      413 => 'It is larger than 100 MB.',
      415 => 'It is not a PDF.',
      _ => 'The reader refused this (${answer.statusCode}).',
    });
  }
}
