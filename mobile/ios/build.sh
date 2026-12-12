#!/usr/bin/env bash
set -euo pipefail
out=${1:?Specify a prepared iOS build directory}
out=$(cd "$out" && pwd)
cd "$out/delta"
xcodebuild -quiet -workspace Delta.xcworkspace -scheme Delta -configuration Release \
    -destination 'generic/platform=iOS' -derivedDataPath "$out/derived" \
    CODE_SIGNING_ALLOWED=NO CODE_SIGNING_REQUIRED=NO CODE_SIGN_IDENTITY='' \
    ENABLE_USER_SCRIPT_SANDBOXING=NO DEVELOPMENT_TEAM= build
app="$out/derived/Build/Products/Release-iphoneos/Delta.app"
test -x "$app/Delta"
mkdir -p "$out/ipa/Payload"
ditto "$app" "$out/ipa/Payload/Delta.app"
licenses="$out/ipa/Payload/Delta.app/FireRedLinkLicenses"
mkdir -p "$licenses"
cp COPYING "$licenses/Delta-AGPL.txt"
cp Cores/GBADeltaCore/GBADeltaCore/Bridge/FireRed/LICENSE-* "$licenses/"
cp Cores/GBADeltaCore/visualboyadvance-m/doc/License.txt "$licenses/VBA-M.txt"
cp Cores/GBCDeltaCore/gambatte/COPYING "$licenses/Gambatte.txt"
cp Cores/NESDeltaCore/nestopia/COPYING "$licenses/Nestopia.txt"
cp Cores/SNESDeltaCore/snes9x/LICENSE "$licenses/Snes9x.txt"
cp Cores/N64DeltaCore/Mupen64Plus/mupen64plus-core/LICENSES "$licenses/Mupen64Plus.txt"
cp Cores/N64DeltaCore/Mupen64Plus/mupen64plus-rsp-hle/LICENSES "$licenses/Mupen64Plus-RSP.txt"
cp Cores/N64DeltaCore/Mupen64Plus/GLideN64/LICENSE "$licenses/GLideN64.txt"
cp Cores/N64DeltaCore/Mupen64Plus/libpng/LICENSE "$licenses/Libpng.txt"
cp Cores/MelonDSDeltaCore/melonDS/LICENSE "$licenses/MelonDS.txt"
cp Cores/GPGXDeltaCore/Sources/GenesisPlusGX/Genesis-Plus-GX/LICENSE.txt "$licenses/GenesisPlusGX.txt"
cd "$out/ipa"
ditto -c -k --keepParent Payload "$out/FireRed-Link-unsigned.ipa"
unzip -tq "$out/FireRed-Link-unsigned.ipa"
