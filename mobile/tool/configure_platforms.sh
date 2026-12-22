#!/usr/bin/env bash
# Generate the Android and iOS project folders and add the permissions the app needs.
# Run once from mobile/:  tool/configure_platforms.sh
set -euo pipefail
cd "$(dirname "$0")/.."

flutter create --platforms=android,ios --org org.openhealth --project-name openhealth_mobile .
rm -f test/widget_test.dart   # the template test refers to a counter app that does not exist

MANIFEST=android/app/src/main/AndroidManifest.xml
for perm in INTERNET CAMERA ACCESS_FINE_LOCATION ACCESS_COARSE_LOCATION ACCESS_NETWORK_STATE; do
  grep -q "android.permission.$perm\"" "$MANIFEST" || \
    sed -i.bak "s#<application#<uses-permission android:name=\"android.permission.$perm\" />\n    <application#" "$MANIFEST"
done
# Allow plain HTTP only for test servers; production should use HTTPS
grep -q usesCleartextTraffic "$MANIFEST" || sed -i.bak 's#<application#<application android:usesCleartextTraffic="true"#' "$MANIFEST"
sed -i.bak 's#android:label="openhealth_mobile"#android:label="OpenHealth"#' "$MANIFEST"
rm -f "$MANIFEST.bak"

PLIST=ios/Runner/Info.plist
if ! grep -q NSCameraUsageDescription "$PLIST"; then
  sed -i.bak 's#<dict>#<dict>\n\t<key>NSCameraUsageDescription</key>\n\t<string>Scan medicine packs</string>\n\t<key>NSLocationWhenInUseUsageDescription</key>\n\t<string>Find the nearest health facility</string>#' "$PLIST"
  rm -f "$PLIST.bak"
fi
echo "Platform folders ready."
