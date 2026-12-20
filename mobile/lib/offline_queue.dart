import 'dart:async';
import 'dart:convert';

import 'package:connectivity_plus/connectivity_plus.dart';
import 'package:path/path.dart' as p;
import 'package:sqflite/sqflite.dart';
import 'package:uuid/uuid.dart';

import 'api.dart';

/// Stores stock transactions made offline and replays them through POST /api/v1/stock/sync.
/// Each item carries a client UUID, so the server ignores duplicates if a replay is retried.
class OfflineQueue {
  OfflineQueue._();
  static final OfflineQueue instance = OfflineQueue._();
  Database? _db;
  StreamSubscription? _sub;
  final _uuid = const Uuid();

  Future<Database> get db async => _db ??= await openDatabase(
        p.join(await getDatabasesPath(), 'openhealth_queue.db'),
        version: 1,
        onCreate: (d, _) => d.execute(
            'CREATE TABLE queue(client_uuid TEXT PRIMARY KEY, kind TEXT, payload TEXT, created_at TEXT, error TEXT)'),
      );

  void start() {
    _sub ??= Connectivity().onConnectivityChanged.listen((results) {
      if (results.any((r) => r != ConnectivityResult.none)) flush();
    });
  }

  Future<int> pending() async =>
      Sqflite.firstIntValue(await (await db).rawQuery('SELECT COUNT(*) FROM queue')) ?? 0;

  /// Try to send now; if offline, keep it in the queue. Returns true when it reached the server.
  Future<bool> submit(String kind, Map<String, dynamic> payload) async {
    final id = _uuid.v4();
    await (await db).insert('queue', {
      'client_uuid': id,
      'kind': kind,
      'payload': jsonEncode(payload),
      'created_at': DateTime.now().toIso8601String(),
    });
    final sent = await flush();
    return sent.contains(id);
  }

  Future<Set<String>> flush() async {
    final d = await db;
    final rows = await d.query('queue', orderBy: 'created_at');
    if (rows.isEmpty || Api.instance.session == null) return {};
    final items = rows
        .map((r) => {'client_uuid': r['client_uuid'], 'kind': r['kind'], 'payload': jsonDecode(r['payload'] as String)})
        .toList();
    try {
      final results = await Api.instance.post('/api/v1/stock/sync', items) as List;
      final done = <String>{};
      for (final r in results) {
        final id = r['client_uuid'] as String;
        if (r['ok'] == true) {
          await d.delete('queue', where: 'client_uuid = ?', whereArgs: [id]);
          done.add(id);
        } else {
          // keep rejected items visible so staff can correct them
          await d.update('queue', {'error': r['error'].toString()}, where: 'client_uuid = ?', whereArgs: [id]);
        }
      }
      return done;
    } on ApiException catch (e) {
      if (e.isNetwork) return {};
      rethrow;
    }
  }

  Future<List<Map<String, Object?>>> items() async => (await db).query('queue', orderBy: 'created_at');

  Future<void> discard(String clientUuid) async =>
      (await db).delete('queue', where: 'client_uuid = ?', whereArgs: [clientUuid]);
}
