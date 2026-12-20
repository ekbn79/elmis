import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../api.dart';

final _dt = DateFormat('EEE d MMM y, HH:mm');

Future<Map<String, dynamic>> _summary() async => (await Api.instance.get('/api/v1/me/summary')) as Map<String, dynamic>;

class MyAppointmentsScreen extends StatefulWidget {
  const MyAppointmentsScreen({super.key});
  @override
  State<MyAppointmentsScreen> createState() => _MyAppointmentsScreenState();
}

class _MyAppointmentsScreenState extends State<MyAppointmentsScreen> {
  late Future<Map<String, dynamic>> _future = _summary();

  Future<void> _cancel(int id) async {
    await Api.instance.patch('/api/v1/appointments/$id', {'status': 'cancelled'});
    setState(() => _future = _summary());
  }

  @override
  Widget build(BuildContext context) {
    return FutureBuilder(
      future: _future,
      builder: (context, snap) {
        if (snap.hasError) return Center(child: Text(snap.error.toString()));
        if (!snap.hasData) return const Center(child: CircularProgressIndicator());
        final appts = snap.data!['appointments'] as List;
        if (appts.isEmpty) return const Center(child: Text('No appointments.'));
        return RefreshIndicator(
          onRefresh: () async => setState(() => _future = _summary()),
          child: ListView(children: [
            for (final a in appts)
              ListTile(
                leading: const Icon(Icons.event),
                title: Text('${a['service']} at ${a['facility']}'),
                subtitle: Text('${_dt.format(DateTime.parse(a['scheduled_at'] as String).toLocal())} · ${a['status']}'),
                trailing: a['status'] == 'booked'
                    ? TextButton(onPressed: () => _cancel(a['id'] as int), child: const Text('Cancel'))
                    : null,
              ),
          ]),
        );
      },
    );
  }
}

class MyMedicinesScreen extends StatelessWidget {
  const MyMedicinesScreen({super.key});

  @override
  Widget build(BuildContext context) {
    return FutureBuilder(
      future: _summary(),
      builder: (context, snap) {
        if (snap.hasError) return Center(child: Text(snap.error.toString()));
        if (!snap.hasData) return const Center(child: CircularProgressIndicator());
        final dispenses = snap.data!['dispenses'] as List;
        final waiting = (snap.data!['prescriptions'] as List).where((p) => p['status'] != 'dispensed').toList();
        final today = DateTime.now();
        return ListView(children: [
          if (waiting.isNotEmpty)
            Card(
              margin: const EdgeInsets.all(12),
              child: ListTile(
                leading: const Icon(Icons.local_pharmacy),
                title: Text('${waiting.length} prescription(s) ready to collect'),
                subtitle: Text(waiting.map((p) => p['facility']).toSet().join(', ')),
              ),
            ),
          for (final d in dispenses)
            ListTile(
              leading: const Icon(Icons.medication),
              title: Text(d['product'] as String),
              subtitle: Text('${d['quantity']} given on ${(d['dispensed_at'] as String).substring(0, 10)}'),
              trailing: d['next_refill_date'] == null
                  ? null
                  : Chip(
                      label: Text('Refill ${d['next_refill_date']}'),
                      backgroundColor: DateTime.parse(d['next_refill_date'] as String).isBefore(today.add(const Duration(days: 3)))
                          ? Colors.orange.shade100
                          : null,
                    ),
            ),
          if (dispenses.isEmpty) const Padding(padding: EdgeInsets.all(24), child: Text('No medicines dispensed yet.')),
        ]);
      },
    );
  }
}
