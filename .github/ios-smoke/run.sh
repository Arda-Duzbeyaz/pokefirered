#!/usr/bin/env bash
# Build the real Delta GBA framework and multiplayer UI in a simulator-only host.
set -euo pipefail
out=${1:?Specify a prepared Delta directory}
sim=.github/ios-smoke
app="$out/Smoke.app"
arch=$(uname -m)
xcodebuild -version
echo "Starting CoreSimulator on $arch"
device=$(python3 "$sim/driver.py" device)
echo "Building the simulator framework for $device"
trap 'xcrun simctl shutdown "$device" || true' EXIT
xcrun simctl boot "$device"
xcodebuild -quiet -project "$out/delta/Cores/GBADeltaCore/GBADeltaCore.xcodeproj" \
    -target GBADeltaCore -configuration Release -sdk iphonesimulator ARCHS="$arch" \
    ONLY_ACTIVE_ARCH=NO CODE_SIGNING_ALLOWED=NO CODE_SIGNING_REQUIRED=NO \
    GCC_OPTIMIZATION_LEVEL=0 SWIFT_OPTIMIZATION_LEVEL=-Onone OTHER_SWIFT_FLAGS="" \
    SYMROOT="$out/products" OBJROOT="$out/objects" build
frameworks="$out/products/Release-iphonesimulator"
mkdir -p "$app/Frameworks"
for name in DeltaCore GBADeltaCore ZIPFoundation; do
    ditto "$frameworks/$name.framework" "$app/Frameworks/$name.framework"
done
# Compile the same view as the device build. DeltaCore also exports State.
view="Delta/Pause Menu/FireRedConnectionView.swift"
if [[ $(xcrun --sdk iphonesimulator --show-sdk-version) == 26.* ]]; then
    git -C "$out/delta" apply --include="$view" "$PWD/mobile/ios/xcode26.diff"
fi
xcrun --sdk iphonesimulator swiftc -swift-version 5 -parse-as-library \
    -sdk "$(xcrun --sdk iphonesimulator --show-sdk-path)" -target "$arch-apple-ios17.4-simulator" \
    -F "$frameworks" -Xlinker -rpath -Xlinker '@executable_path/Frameworks' \
    "$sim/Smoke.swift" "$out/delta/$view" -o "$app/Smoke"
python3 "$sim/driver.py" bundle "$app"
codesign --force --deep --sign - "$app"
xcrun simctl bootstatus "$device"
xcrun simctl install "$device" "$app"
if ! python3 "$sim/driver.py" "$device" "$out/menu.png"; then
    xcrun simctl io "$device" screenshot "$out/failure.png" || true
    xcrun simctl spawn "$device" log show --last 2m --style compact --predicate 'process == "Smoke"' | tail -60 || true
    exit 1
fi
