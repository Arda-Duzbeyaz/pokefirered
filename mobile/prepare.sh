#!/usr/bin/env bash
# Recreate a source fork at its pinned upstream revisions.
set -euo pipefail
root=$(cd "$(dirname "$0")" && pwd)
platform=${1:?Specify android, ios or core-tests}
out=${2:?Specify a new build directory}
mkdir -p "$out"
out=$(cd "$out" && pwd)

checkout() {
    local name=$1 url=$2 revision=$3
    git init -q "$out/$name"
    git -C "$out/$name" fetch -q --depth=1 "$url" "$revision"
    git -C "$out/$name" checkout -q --detach FETCH_HEAD
    test "$(git -C "$out/$name" rev-parse HEAD)" = "$revision"
}

checkout json https://github.com/nlohmann/json.git 9cca280a4d0ccf0c08f47a99aa71d1b0e52f8d03
checkout sha https://github.com/okdshin/PicoSHA2.git 161cb3fc4170fa7a3eca9e582cebd27cc4d1fe29
install_bridge() {
    mkdir -p "$1/nlohmann"
    cp "$root/common/"{bridge.h,bridge.cpp} "$1/"
    cp "$root/common/LICENSE" "$1/LICENSE-FireRedLink"
    cp "$out/json/single_include/nlohmann/json.hpp" "$1/nlohmann/"
    cp "$out/sha/picosha2.h" "$1/"
    cp "$out/json/LICENSE.MIT" "$1/LICENSE-nlohmann"
    cp "$out/sha/LICENSE" "$1/LICENSE-PicoSHA2"
}
submodules() {
    git -C "$1" -c 'url.https://github.com/.insteadOf=git@github.com:' \
        -c 'url.https://github.com/pnggroup/libpng.git.insteadOf=git://git.code.sf.net/p/libpng/code' \
        submodule update --init --recursive --depth 1 --jobs 4
}

mgba_revision=26b7884bc25a5933960f3cdcd98bac1ae14d42e2
vbam_revision=453fa0decf179360926fb417725a794aa496d6e3
case "$platform" in
    core-tests)
        checkout mgba https://github.com/mgba-emu/mgba.git "$mgba_revision"
        checkout vbam https://github.com/visualboyadvance-m/visualboyadvance-m.git "$vbam_revision"
        ;;
    android)
        checkout libretrodroid https://github.com/Swordfish90/LibretroDroid.git aa8a84ca9343f3c632e702232b03504dc93c4d31
        checkout mgba https://github.com/mgba-emu/mgba.git "$mgba_revision"
        submodules "$out/libretrodroid"
        git -C "$out/libretrodroid" apply "$root/android/libretrodroid.patch"
        install_bridge "$out/libretrodroid/libretrodroid/src/main/cpp/firered"
        cp "$root/android/SampleActivity.kt"            "$out/libretrodroid/app/src/main/java/com/swordfish/libretrodroid/SampleActivity.kt"
        rm -rf "$out/libretrodroid/app/src/main/jniLibs"
        ;;
    ios)
        checkout delta https://github.com/rileytestut/Delta.git 5331b81c593d3fed20acfaea4d4465c993c60f71
        submodules "$out/delta"
        test "$(git -C "$out/delta/Cores/GBADeltaCore/visualboyadvance-m" rev-parse HEAD)" = "$vbam_revision"
        git -C "$out/delta" apply "$root/ios/delta.patch"
        git -C "$out/delta/Cores/GBADeltaCore" apply "$root/ios/gbadeltacore.patch"
        cp "$root/ios/FireRedConnectionView.swift" "$out/delta/Delta/Pause Menu/"
        install_bridge "$out/delta/Cores/GBADeltaCore/GBADeltaCore/Bridge/FireRed"
        ;;
    *) echo "Unknown platform '$platform'" >&2; exit 2 ;;
esac
