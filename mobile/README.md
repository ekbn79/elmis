# OpenHealth mobile (Flutter)

One app for patients, community health workers and facility staff. The menu changes with the signed-in role.

| Role | Tabs |
| --- | --- |
| Patient | Find care, Appointments, Medicines |
| CHW, clinician | Find care, Patients (register and book) |
| Store officer, dispenser | Find care, Stock, Receive (GS1 scan, works offline), Dispense |

## Build

The repository holds the Dart code only. Generate the platform folders once, then run:

```bash
cd mobile
tool/configure_platforms.sh        # creates android/ and ios/ and adds the permissions below
flutter pub get
flutter run --dart-define=API_URL=https://your-server.example.org
```

`10.0.2.2:8000` (the default) reaches a local API from the Android emulator.

## Platform permissions

`tool/configure_platforms.sh` adds these for you; they are listed here for reference.

Android, `android/app/src/main/AndroidManifest.xml` (inside `<manifest>`):

```xml
<uses-permission android:name="android.permission.INTERNET" />
<uses-permission android:name="android.permission.CAMERA" />
<uses-permission android:name="android.permission.ACCESS_FINE_LOCATION" />
<uses-permission android:name="android.permission.ACCESS_COARSE_LOCATION" />
```

For a plain-HTTP test server also add `android:usesCleartextTraffic="true"` to `<application>`; use HTTPS in production.

iOS, `ios/Runner/Info.plist`: add `NSCameraUsageDescription` ("Scan medicine packs") and `NSLocationWhenInUseUsageDescription` ("Find the nearest facility").

## Offline use

Receipts scanned without a connection are stored in a local SQLite queue with a client UUID. The queue is replayed to `POST /api/v1/stock/sync` when connectivity returns or when the sync icon is tapped; the server ignores duplicates.
