#!/usr/bin/env bash
set -euo pipefail
out=${1:?Specify a prepared iOS build directory}
out=$(cd "$out" && pwd)
root=$(cd "$(dirname "$0")/../.." && pwd)
revision=$(git -C "$root" rev-parse HEAD)
cd "$out/delta"
# The pinned Delta release also targets newer APIs. Use its conventional
# display and pause layouts on the older builder, leaving the bridge intact.
sdk=$(xcrun --sdk iphoneos --show-sdk-version)
compat="$root/mobile/ios/xcode26.diff"
case "$sdk" in
    26.5*)
        # Use Delta's bundled ModernIcon on this SDK. The metadata
        # adjustment applies to Xcode's mapping source files only.
        if ! git apply --reverse --check --quiet "$compat"; then
            git apply "$compat"
        fi
        ;;
    27.2*) ;;
    *) echo "Unsupported iPhone SDK $sdk. Use Xcode 26.6 or 27.2." >&2; exit 1 ;;
esac
xcodebuild -quiet -workspace Delta.xcworkspace -scheme Delta -configuration Release \
    -destination 'generic/platform=iOS' -derivedDataPath "$out/derived" \
    CODE_SIGNING_ALLOWED=NO CODE_SIGNING_REQUIRED=NO CODE_SIGN_IDENTITY='' \
    ENABLE_USER_SCRIPT_SANDBOXING=NO DEVELOPMENT_TEAM= build
app="$out/derived/Build/Products/Release-iphoneos/Delta.app"
test -x "$app/Delta"
stage=$(mktemp -d "$out/ipa.XXXXXX")
trap 'rm -rf "$stage"' EXIT
mkdir -p "$stage/Payload"
ditto "$app" "$stage/Payload/Delta.app"
licenses="$stage/Payload/Delta.app/FireRedLinkLicenses"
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
cat > "$licenses/SOURCE.txt" <<EOF
FireRed Link is a modified build of Delta for private multiplayer games.
Delta and modifications, pinned sources, patch files and build commands
https://github.com/Arda-Duzbeyaz/pokefirered/tree/$revision/mobile
iPhone SDK $sdk
Upstream Delta https://github.com/rileytestut/Delta/tree/$(git rev-parse HEAD)
EOF
cd "$stage"
ditto -c -k --keepParent Payload "$out/FireRed-Link-unsigned.ipa"
unzip -tq "$out/FireRed-Link-unsigned.ipa"
