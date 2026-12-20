import 'dart:convert';

import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:http/http.dart' as http;

/// Set at build time:  flutter run --dart-define=API_URL=https://elmis.example.org
const String apiUrl = String.fromEnvironment('API_URL', defaultValue: 'http://10.0.2.2:8000');

class ApiException implements Exception {
  ApiException(this.status, this.message);
  final int status;
  final String message;
  bool get isNetwork => status == 0;
  @override
  String toString() => message;
}

class Session {
  Session({required this.token, required this.user});
  final String token;
  final Map<String, dynamic> user;
  String get role => user['role'] as String;
  int? get facilityId => user['facility_id'] as int?;
  int? get patientId => user['patient_id'] as int?;
  bool get isPatient => role == 'patient';
  bool get isStaff => !isPatient;
}

class Api {
  Api._();
  static final Api instance = Api._();
  static const _storage = FlutterSecureStorage();
  Session? session;

  Future<Session?> restore() async {
    final token = await _storage.read(key: 'token');
    if (token == null) return null;
    try {
      final me = await _send('GET', '/api/v1/auth/me', token: token) as Map<String, dynamic>;
      session = Session(token: token, user: me);
      return session;
    } catch (_) {
      await _storage.delete(key: 'token');
      return null;
    }
  }

  Future<Session> login(String username, String password) async {
    final res = await http
        .post(Uri.parse('$apiUrl/api/v1/auth/token'), body: {'username': username, 'password': password})
        .timeout(const Duration(seconds: 20));
    final data = jsonDecode(res.body);
    if (res.statusCode != 200) throw ApiException(res.statusCode, data['detail']?.toString() ?? 'Sign-in failed');
    await _storage.write(key: 'token', value: data['access_token'] as String);
    session = Session(token: data['access_token'] as String, user: Map<String, dynamic>.from(data['user'] as Map));
    return session!;
  }

  Future<void> logout() async {
    session = null;
    await _storage.delete(key: 'token');
  }

  Future<dynamic> get(String path) => _send('GET', path);
  Future<dynamic> post(String path, Object body) => _send('POST', path, body: body);
  Future<dynamic> patch(String path, Object body) => _send('PATCH', path, body: body);

  Future<dynamic> _send(String method, String path, {Object? body, String? token}) async {
    final headers = <String, String>{'Content-Type': 'application/json'};
    final t = token ?? session?.token;
    if (t != null) headers['Authorization'] = 'Bearer $t';
    final req = http.Request(method, Uri.parse('$apiUrl$path'))..headers.addAll(headers);
    if (body != null) req.body = jsonEncode(body);
    http.Response res;
    try {
      res = await http.Response.fromStream(await req.send().timeout(const Duration(seconds: 25)));
    } catch (e) {
      throw ApiException(0, 'No connection to the server');
    }
    final data = res.body.isEmpty ? null : jsonDecode(res.body);
    if (res.statusCode >= 400) {
      final detail = data is Map ? (data['detail'] ?? res.reasonPhrase) : res.reasonPhrase;
      throw ApiException(res.statusCode, detail.toString());
    }
    return data;
  }
}
