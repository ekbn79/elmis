import 'package:flutter/material.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:geolocator/geolocator.dart';
import 'package:latlong2/latlong.dart';

import '../api.dart';

/// Nearest facilities with live stock status for a chosen medicine (AI-ranked by the server).
class FinderScreen extends StatefulWidget {
  const FinderScreen({super.key});
  @override
  State<FinderScreen> createState() => _FinderScreenState();
}

class _FinderScreenState extends State<FinderScreen> {
  LatLng? _pos;
  List<dynamic> _products = [];
  int? _productId;
  List<dynamic> _results = [];
  String? _message;
  bool _loading = false;

  @override
  void initState() {
    super.initState();
    Api.instance.get('/api/v1/products').then((p) => setState(() => _products = p as List)).catchError((_) {});
    _locate();
  }

  Future<void> _locate() async {
    try {
      var perm = await Geolocator.checkPermission();
      if (perm == LocationPermission.denied) perm = await Geolocator.requestPermission();
      if (perm == LocationPermission.denied || perm == LocationPermission.deniedForever) {
        setState(() => _message = 'Location is off. Tap the map to choose where to search from.');
        _pos = const LatLng(-13.90, 33.80);
      } else {
        final p = await Geolocator.getCurrentPosition(locationSettings: const LocationSettings(accuracy: LocationAccuracy.medium));
        _pos = LatLng(p.latitude, p.longitude);
      }
    } catch (_) {
      _pos = const LatLng(-13.90, 33.80);
    }
    _search();
  }

  Future<void> _search() async {
    if (_pos == null) return;
    setState(() => _loading = true);
    try {
      final q = 'lat=${_pos!.latitude}&lon=${_pos!.longitude}&radius_km=30${_productId != null ? '&product_id=$_productId' : ''}';
      final r = await Api.instance.get('/api/v1/facilities/nearby?$q') as Map<String, dynamic>;
      setState(() {
        _results = r['results'] as List;
        if (_results.isEmpty) _message = 'No facility within 30 km.';
      });
    } on ApiException catch (e) {
      setState(() => _message = e.message);
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Color _colour(String? status) => switch (status) {
        'in_stock' => Colors.green.shade700,
        'low' => Colors.orange.shade800,
        'stocked_out' => Colors.red.shade700,
        _ => Theme.of(context).colorScheme.primary,
      };

  @override
  Widget build(BuildContext context) {
    return Column(children: [
      Padding(
        padding: const EdgeInsets.fromLTRB(12, 12, 12, 0),
        child: DropdownButtonFormField<int?>(
          initialValue: _productId,
          isExpanded: true,
          decoration: const InputDecoration(labelText: 'Medicine I need (optional)'),
          items: [
            const DropdownMenuItem(value: null, child: Text('Any facility')),
            for (final p in _products) DropdownMenuItem(value: p['id'] as int, child: Text(p['name'] as String)),
          ],
          onChanged: (v) {
            setState(() => _productId = v);
            _search();
          },
        ),
      ),
      SizedBox(
        height: 260,
        child: _pos == null
            ? const Center(child: CircularProgressIndicator())
            : FlutterMap(
                options: MapOptions(
                  initialCenter: _pos!,
                  initialZoom: 10,
                  onTap: (_, p) {
                    _pos = p;
                    _search();
                  },
                ),
                children: [
                  TileLayer(urlTemplate: 'https://tile.openstreetmap.org/{z}/{x}/{y}.png', userAgentPackageName: 'org.openhealth.mobile'),
                  MarkerLayer(markers: [
                    Marker(point: _pos!, child: const Icon(Icons.my_location, color: Colors.black)),
                    for (final f in _results)
                      Marker(
                        point: LatLng((f['latitude'] as num).toDouble(), (f['longitude'] as num).toDouble()),
                        child: Icon(Icons.local_hospital, color: _colour(f['stock_status'] as String?)),
                      ),
                  ]),
                  const RichAttributionWidget(attributions: [TextSourceAttribution('OpenStreetMap contributors')]),
                ],
              ),
      ),
      if (_loading) const LinearProgressIndicator(),
      if (_message != null && _results.isEmpty) Padding(padding: const EdgeInsets.all(12), child: Text(_message!)),
      Expanded(
        child: ListView.separated(
          itemCount: _results.length,
          separatorBuilder: (_, __) => const Divider(height: 1),
          itemBuilder: (_, i) {
            final f = _results[i] as Map<String, dynamic>;
            final status = f['stock_status'] as String?;
            return ListTile(
              leading: CircleAvatar(backgroundColor: _colour(status), child: Text('${i + 1}', style: const TextStyle(color: Colors.white))),
              title: Text(f['name'] as String),
              subtitle: Text([
                '${f['distance_km']} km',
                (f['level'] as String).replaceAll('_', ' '),
                if (f['opening_hours'] != null) f['opening_hours'],
                if (status != null) 'Stock: ${status.replaceAll('_', ' ')}',
              ].join(' · ')),
              trailing: f['phone'] != null ? const Icon(Icons.phone) : null,
            );
          },
        ),
      ),
    ]);
  }
}
