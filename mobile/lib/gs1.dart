/// Parse a GS1 DataMatrix payload (AI 01 GTIN, 17 expiry, 10 batch, 21 serial).
class Gs1Data {
  Gs1Data({this.gtin, this.batch, this.expiry, this.serial});
  final String? gtin;
  final String? batch;
  final DateTime? expiry;
  final String? serial;

  /// The server also parses GS1, so the raw string can be sent as gs1_code.
  String toBracketed() => [
        if (gtin != null) '(01)$gtin',
        if (expiry != null)
          '(17)${(expiry!.year % 100).toString().padLeft(2, '0')}${expiry!.month.toString().padLeft(2, '0')}${expiry!.day.toString().padLeft(2, '0')}',
        if (batch != null) '(10)$batch',
        if (serial != null) '(21)$serial',
      ].join();
}

Gs1Data parseGs1(String raw) {
  var s = raw.replaceAll(']d2', '').replaceAll(']C1', '');
  const gs = '\u001d';
  String? gtin, batch, serial;
  DateTime? expiry;
  var i = 0;
  while (i + 2 <= s.length) {
    final ai = s.substring(i, i + 2);
    i += 2;
    if (ai == '01' && i + 14 <= s.length) {
      gtin = s.substring(i, i + 14);
      i += 14;
    } else if (ai == '17' && i + 6 <= s.length) {
      final y = 2000 + int.parse(s.substring(i, i + 2));
      final m = int.parse(s.substring(i + 2, i + 4));
      var d = int.parse(s.substring(i + 4, i + 6));
      if (d == 0) d = DateTime(y, m + 1, 0).day; // day 00 = last day of month
      expiry = DateTime(y, m, d);
      i += 6;
    } else if (ai == '10' || ai == '21') {
      var end = s.indexOf(gs, i);
      if (end == -1) end = s.length;
      final v = s.substring(i, end);
      if (ai == '10') {
        batch = v;
      } else {
        serial = v;
      }
      i = end + 1;
    } else {
      break;
    }
  }
  return Gs1Data(gtin: gtin, batch: batch, expiry: expiry, serial: serial);
}
