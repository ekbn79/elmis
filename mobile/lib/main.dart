import 'package:flutter/material.dart';

import 'api.dart';
import 'offline_queue.dart';
import 'screens/finder_screen.dart';
import 'screens/login_screen.dart';
import 'screens/patient_screens.dart';
import 'screens/staff_screens.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(const OpenHealthApp());
}

class OpenHealthApp extends StatelessWidget {
  const OpenHealthApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'OpenHealth',
      theme: ThemeData(colorSchemeSeed: const Color(0xFF0F6E7A), useMaterial3: true),
      home: const Root(),
    );
  }
}

class Root extends StatefulWidget {
  const Root({super.key});
  @override
  State<Root> createState() => _RootState();
}

class _RootState extends State<Root> {
  bool _loading = true;

  @override
  void initState() {
    super.initState();
    Api.instance.restore().then((_) {
      OfflineQueue.instance.start();
      setState(() => _loading = false);
    });
  }

  @override
  Widget build(BuildContext context) {
    if (_loading) return const Scaffold(body: Center(child: CircularProgressIndicator()));
    final s = Api.instance.session;
    if (s == null) return LoginScreen(onLoggedIn: () => setState(() {}));
    return HomeShell(onLogout: () async {
      await Api.instance.logout();
      setState(() {});
    });
  }
}

/// Bottom navigation that changes with the user's role.
class HomeShell extends StatefulWidget {
  const HomeShell({super.key, required this.onLogout});
  final VoidCallback onLogout;
  @override
  State<HomeShell> createState() => _HomeShellState();
}

class _HomeShellState extends State<HomeShell> {
  int _index = 0;

  @override
  Widget build(BuildContext context) {
    final s = Api.instance.session!;
    final tabs = <(String, IconData, Widget)>[
      ('Find care', Icons.place_outlined, const FinderScreen()),
      if (s.isPatient) ...[
        ('Appointments', Icons.event_outlined, const MyAppointmentsScreen()),
        ('Medicines', Icons.medication_outlined, const MyMedicinesScreen()),
      ],
      if (s.role == 'chw' || s.role == 'clinician') ('Patients', Icons.people_outline, const RegisterPatientScreen()),
      if (['store_officer', 'dispenser', 'district_pharmacist', 'admin'].contains(s.role)) ...[
        ('Stock', Icons.inventory_2_outlined, const StockScreen()),
        ('Receive', Icons.qr_code_scanner, const ReceiveScreen()),
      ],
      if (s.role == 'dispenser' || s.role == 'admin') ('Dispense', Icons.local_pharmacy_outlined, const DispenseQueueScreen()),
    ];
    if (_index >= tabs.length) _index = 0;
    return Scaffold(
      appBar: AppBar(
        title: Text(tabs[_index].$1),
        actions: [
          if (s.isStaff) const SyncBadge(),
          IconButton(icon: const Icon(Icons.logout), tooltip: 'Sign out', onPressed: widget.onLogout),
        ],
      ),
      body: tabs[_index].$3,
      bottomNavigationBar: tabs.length < 2
          ? null
          : NavigationBar(
              selectedIndex: _index,
              onDestinationSelected: (i) => setState(() => _index = i),
              destinations: [for (final t in tabs) NavigationDestination(icon: Icon(t.$2), label: t.$1)],
            ),
    );
  }
}
