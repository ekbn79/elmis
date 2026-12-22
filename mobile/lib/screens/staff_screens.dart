import 'package:flutter/material.dart';
import 'package:mobile_scanner/mobile_scanner.dart';

import '../api.dart';
import '../gs1.dart';
import '../offline_queue.dart';

/// Shows how many offline transactions are waiting; tap to send now.
class SyncBadge extends StatefulWidget {
  const SyncBadge({super.key});
  @override
  State<SyncBadge> createState() => _SyncBadgeState();
}

class _SyncBadgeState extends State<SyncBadge> {
  int _pending = 0;

  @override
  void initState() {
    super.initState();
    _refresh();
  }

  Future<void> _refresh() async {
    final n = await OfflineQueue.instance.pending();
    if (mounted) setState(() => _pending = n);
  }

  @override
  Widget build(BuildContext context) {
    return IconButton(
      tooltip: '$_pending waiting to sync',
      icon: Badge(isLabelVisible: _pending > 0, label: Text('$_pending'), child: const Icon(Icons.sync)),
      onPressed: () async {
        await OfflineQueue.instance.flush();
        await _refresh();
      },
    );
  }
}

class StockScreen extends StatefulWidget {
  const StockScreen({super.key});
  @override
  State<StockScreen> createState() => _StockScreenState();
}

class _StockScreenState extends State<StockScreen> {
  late Future<List<dynamic>> _future = _load();

  Future<List<dynamic>> _load() async =>
      (await Api.instance.get('/api/v1/stock/${Api.instance.session!.facilityId}')) as List<dynamic>;

  Color _colour(String s) => switch (s) {
        'stocked_out' => Colors.red.shade700,
        'low' => Colors.orange.shade800,
        'overstocked' => Colors.blueGrey,
        _ => Colors.green.shade700,
      };

  @override
  Widget build(BuildContext context) {
    return FutureBuilder(
      future: _future,
      builder: (context, snap) {
        if (snap.hasError) return Center(child: Text(snap.error.toString()));
        if (!snap.hasData) return const Center(child: CircularProgressIndicator());
        return RefreshIndicator(
          onRefresh: () async => setState(() => _future = _load()),
          child: ListView(children: [
            for (final r in snap.data!)
              ExpansionTile(
                leading: Icon(Icons.circle, size: 14, color: _colour(r['status'] as String)),
                title: Text(r['product_name'] as String),
                subtitle: Text('${r['stock_on_hand']} ${r['unit']} · ${r['months_of_stock'] ?? '-'} months · ${(r['status'] as String).replaceAll('_', ' ')}'),
                children: [
                  for (final l in r['lots'] as List)
                    ListTile(
                      dense: true,
                      title: Text('Batch ${l['batch_number']}'),
                      subtitle: Text('Expires ${l['expiry_date']}${l['expired'] == true ? ' (EXPIRED)' : ''}'),
                      trailing: Text('${l['balance']}'),
                    ),
                ],
              ),
          ]),
        );
      },
    );
  }
}

/// Receive stock by scanning the GS1 DataMatrix on the pack. Works offline.
class ReceiveScreen extends StatefulWidget {
  const ReceiveScreen({super.key});
  @override
  State<ReceiveScreen> createState() => _ReceiveScreenState();
}

class _ReceiveScreenState extends State<ReceiveScreen> {
  Gs1Data? _scan;
  final _qty = TextEditingController();
  String? _result;
  bool _scanning = false;

  Future<void> _save() async {
    final qty = int.tryParse(_qty.text);
    if (_scan == null || qty == null || qty <= 0) return;
    final sent = await OfflineQueue.instance.submit('receipt', {
      'facility_id': Api.instance.session!.facilityId,
      'gs1_code': _scan!.toBracketed(),
      'quantity': qty,
    });
    setState(() {
      _result = sent ? 'Received and recorded.' : 'Saved offline. It will be sent when you are back online.';
      _scan = null;
      _qty.clear();
    });
  }

  @override
  Widget build(BuildContext context) {
    if (_scanning) {
      return MobileScanner(
        onDetect: (capture) {
          final raw = capture.barcodes.firstOrNull?.rawValue;
          if (raw == null) return;
          final parsed = parseGs1(raw);
          if (parsed.gtin == null) return;
          setState(() {
            _scan = parsed;
            _scanning = false;
          });
        },
      );
    }
    return ListView(padding: const EdgeInsets.all(16), children: [
      if (_result != null) Card(child: ListTile(leading: const Icon(Icons.check_circle), title: Text(_result!))),
      FilledButton.icon(
        icon: const Icon(Icons.qr_code_scanner),
        label: const Text('Scan pack'),
        onPressed: () => setState(() {
          _scanning = true;
          _result = null;
        }),
      ),
      const SizedBox(height: 16),
      if (_scan != null) ...[
        ListTile(title: const Text('GTIN'), trailing: Text(_scan!.gtin ?? '')),
        ListTile(title: const Text('Batch'), trailing: Text(_scan!.batch ?? 'missing')),
        ListTile(
            title: const Text('Expiry'),
            trailing: Text(_scan!.expiry?.toIso8601String().substring(0, 10) ?? 'missing')),
        TextField(controller: _qty, keyboardType: TextInputType.number, decoration: const InputDecoration(labelText: 'Quantity received')),
        const SizedBox(height: 16),
        FilledButton(onPressed: (_scan!.batch != null && _scan!.expiry != null) ? _save : null, child: const Text('Save receipt')),
      ],
    ]);
  }
}

class DispenseQueueScreen extends StatefulWidget {
  const DispenseQueueScreen({super.key});
  @override
  State<DispenseQueueScreen> createState() => _DispenseQueueScreenState();
}

class _DispenseQueueScreenState extends State<DispenseQueueScreen> {
  late Future<List<dynamic>> _future = _load();

  Future<List<dynamic>> _load() async =>
      (await Api.instance.get('/api/v1/dispensing/queue?facility_id=${Api.instance.session!.facilityId}')) as List<dynamic>;

  Future<void> _dispense(Map<String, dynamic> item) async {
    final messenger = ScaffoldMessenger.of(context);
    try {
      final r = await Api.instance.post('/api/v1/dispensing/dispense', {
        'prescription_item_id': item['id'],
        'quantity': item['quantity_remaining'],
      }) as Map<String, dynamic>;
      final batches = (r['dispenses'] as List).map((d) => '${d['quantity']} from ${d['batch_number']}').join(', ');
      messenger.showSnackBar(SnackBar(content: Text('Dispensed $batches')));
      setState(() => _future = _load());
    } on ApiException catch (e) {
      messenger.showSnackBar(SnackBar(content: Text(e.message)));
    }
  }

  @override
  Widget build(BuildContext context) {
    return FutureBuilder(
      future: _future,
      builder: (context, snap) {
        if (snap.hasError) return Center(child: Text(snap.error.toString()));
        if (!snap.hasData) return const Center(child: CircularProgressIndicator());
        if (snap.data!.isEmpty) return const Center(child: Text('No prescriptions waiting.'));
        return RefreshIndicator(
          onRefresh: () async => setState(() => _future = _load()),
          child: ListView(children: [
            for (final rx in snap.data!)
              Card(
                margin: const EdgeInsets.fromLTRB(12, 12, 12, 0),
                child: Column(children: [
                  ListTile(
                    title: Text(rx['patient']['name'] as String),
                    subtitle: Text('${rx['patient']['mrn']} · ${rx['source'] == 'emr' ? 'from EMR' : 'local'}'),
                  ),
                  if (rx['patient']['allergies'] != null)
                    ListTile(leading: const Icon(Icons.warning, color: Colors.red), title: Text('Allergies: ${rx['patient']['allergies']}')),
                  for (final i in (rx['items'] as List).where((i) => (i['quantity_remaining'] as int) > 0))
                    ListTile(
                      title: Text(i['product_name'] as String),
                      subtitle: Text('${i['dose_instructions']}\n${i['quantity_remaining']} ${i['unit']} · ${i['stock_available']} in stock'),
                      isThreeLine: true,
                      trailing: FilledButton(
                        onPressed: (i['stock_available'] as int) > 0 ? () => _dispense(Map<String, dynamic>.from(i as Map)) : null,
                        child: const Text('Give'),
                      ),
                    ),
                ]),
              ),
          ]),
        );
      },
    );
  }
}

/// CHW / clinician: register a patient and book them into a facility.
class RegisterPatientScreen extends StatefulWidget {
  const RegisterPatientScreen({super.key});
  @override
  State<RegisterPatientScreen> createState() => _RegisterPatientScreenState();
}

class _RegisterPatientScreenState extends State<RegisterPatientScreen> {
  final _given = TextEditingController();
  final _family = TextEditingController();
  final _nid = TextEditingController();
  final _phone = TextEditingController();
  String _sex = 'female';
  String _service = 'OPD';
  String? _message;

  Future<void> _save() async {
    try {
      final p = await Api.instance.post('/api/v1/patients', {
        'given_name': _given.text.trim(),
        'family_name': _family.text.trim(),
        'sex': _sex,
        'national_id': _nid.text.trim().isEmpty ? null : _nid.text.trim(),
        'phone': _phone.text.trim().isEmpty ? null : _phone.text.trim(),
      }) as Map<String, dynamic>;
      final when = DateTime.now().add(const Duration(days: 1));
      await Api.instance.post('/api/v1/appointments', {
        'patient_id': p['id'],
        'facility_id': Api.instance.session!.facilityId,
        'service': _service,
        'scheduled_at': DateTime(when.year, when.month, when.day, 8).toUtc().toIso8601String(),
      });
      setState(() => _message = 'Registered ${p['given_name']} (${p['mrn']}) and booked $_service for tomorrow 08:00.');
      for (final c in [_given, _family, _nid, _phone]) {
        c.clear();
      }
    } on ApiException catch (e) {
      setState(() => _message = e.message);
    }
  }

  @override
  Widget build(BuildContext context) {
    return ListView(padding: const EdgeInsets.all(16), children: [
      if (_message != null) Card(child: Padding(padding: const EdgeInsets.all(12), child: Text(_message!))),
      TextField(controller: _given, decoration: const InputDecoration(labelText: 'Given name')),
      TextField(controller: _family, decoration: const InputDecoration(labelText: 'Family name')),
      DropdownButtonFormField(
        initialValue: _sex,
        decoration: const InputDecoration(labelText: 'Sex'),
        items: const [
          DropdownMenuItem(value: 'female', child: Text('Female')),
          DropdownMenuItem(value: 'male', child: Text('Male')),
          DropdownMenuItem(value: 'other', child: Text('Other')),
        ],
        onChanged: (v) => setState(() => _sex = v!),
      ),
      TextField(controller: _nid, decoration: const InputDecoration(labelText: 'National ID (optional)')),
      TextField(controller: _phone, decoration: const InputDecoration(labelText: 'Phone (optional)'), keyboardType: TextInputType.phone),
      DropdownButtonFormField(
        initialValue: _service,
        decoration: const InputDecoration(labelText: 'Book for'),
        items: const ['OPD', 'ANC', 'ART refill', 'Immunisation', 'NCD clinic']
            .map((s) => DropdownMenuItem(value: s, child: Text(s)))
            .toList(),
        onChanged: (v) => setState(() => _service = v!),
      ),
      const SizedBox(height: 16),
      FilledButton(onPressed: _save, child: const Text('Register and book')),
    ]);
  }
}
