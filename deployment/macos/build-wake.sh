#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../.."
mkdir -p memory
dest="$PWD/memory/Floki Wake.app"
stage=$(mktemp -d "$PWD/memory/wake.XXXXXXXX")
trap 'rm -rf "$stage"' EXIT
bundle="$stage/Floki Wake.app"
mkdir -p "$bundle/Contents/MacOS"
cat >"$bundle/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
<key>CFBundleExecutable</key><string>FlokiWake</string>
<key>CFBundleName</key><string>Floki Wake</string>
<key>CFBundleIdentifier</key><string>com.neuroos.floki.wake</string>
<key>CFBundleVersion</key><string>1</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>LSUIElement</key><true/>
<key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
<key>NSMicrophoneUsageDescription</key><string>Listen for Floki on this Mac while the menu bar listener is enabled.</string>
<key>NSSpeechRecognitionUsageDescription</key><string>Recognize Floki and spoken instructions locally. Only the task text is sent to the local Floki service.</string>
</dict></plist>
PLIST
cp deployment/macos/FlokiWake.swift "$stage/main.swift"
xcrun swiftc -swift-version 5 deployment/macos/VoiceCore.swift deployment/macos/MacControl.swift deployment/macos/MacVisual.swift "$stage/main.swift" -o "$bundle/Contents/MacOS/FlokiWake"
plutil -lint "$bundle/Contents/Info.plist"
codesign --force --sign - "$bundle"
codesign --verify --strict "$bundle"
"$bundle/Contents/MacOS/FlokiWake" --self-test
if [[ -e "$dest" || -L "$dest" ]]; then
  [[ ! -L "$dest" && "$(plutil -extract CFBundleIdentifier raw "$dest/Contents/Info.plist")" == com.neuroos.floki.wake ]] || exit 1
  "$bundle/Contents/MacOS/FlokiWake" --quit-existing "$dest"
  mv "$dest" "$stage/old.app"
fi
mv "$bundle" "$dest" || { [[ ! -e "$stage/old.app" ]] || mv "$stage/old.app" "$dest"; exit 1; }
