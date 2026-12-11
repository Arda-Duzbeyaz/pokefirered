#!/usr/bin/env bash
set -euo pipefail
out=${1:?Specify a prepared iOS build directory}
out=$(cd "$out" && pwd)
cd "$out/delta"
xcodebuild -workspace Delta.xcworkspace -scheme Delta -configuration Release \
    -destination 'generic/platform=iOS' -derivedDataPath "$out/derived" \
    CODE_SIGNING_ALLOWED=NO CODE_SIGNING_REQUIRED=NO CODE_SIGN_IDENTITY='' \
    ENABLE_USER_SCRIPT_SANDBOXING=NO build
app="$out/derived/Build/Products/Release-iphoneos/Delta.app"
test -x "$app/Delta"
mkdir -p "$out/ipa/Payload"
ditto "$app" "$out/ipa/Payload/Delta.app"
mkdir -p "$out/ipa/Payload/Delta.app/FireRedLinkLicenses"
cp COPYING "$out/ipa/Payload/Delta.app/FireRedLinkLicenses/Delta-AGPL.txt"
cp Cores/GBADeltaCore/GBADeltaCore/Bridge/FireRed/LICENSE-* "$out/ipa/Payload/Delta.app/FireRedLinkLicenses/"
cd "$out/ipa"
ditto -c -k --keepParent Payload "$out/FireRed-Link-unsigned.ipa"
unzip -tq "$out/FireRed-Link-unsigned.ipa"
