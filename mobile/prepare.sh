#!/usr/bin/env bash
# Recreate a source fork at its pinned upstream revisions.
set -euo pipefail
root=$(cd "$(dirname "$0")" && pwd)
platform=${1:?Specify android or ios}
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

case "$platform" in
    android)
        checkout libretrodroid https://github.com/Swordfish90/LibretroDroid.git aa8a84ca9343f3c632e702232b03504dc93c4d31
        checkout mgba https://github.com/mgba-emu/mgba.git 26b7884bc25a5933960f3cdcd98bac1ae14d42e2
        submodules "$out/libretrodroid"
        git -C "$out/libretrodroid" apply "$root/android/libretrodroid.patch"
        install_bridge "$out/libretrodroid/libretrodroid/src/main/cpp/firered"
        cp "$root/android/SampleActivity.kt"            "$out/libretrodroid/app/src/main/java/com/swordfish/libretrodroid/SampleActivity.kt"
        rm -rf "$out/libretrodroid/app/src/main/jniLibs"
        ;;
    ios)
        checkout delta https://github.com/rileytestut/Delta.git 5331b81c593d3fed20acfaea4d4465c993c60f71
        submodules "$out/delta"
        git -C "$out/delta" apply "$root/ios/delta.patch"
        git -C "$out/delta/Cores/GBADeltaCore" apply "$root/ios/gbadeltacore.patch"
        install_bridge "$out/delta/Cores/GBADeltaCore/GBADeltaCore/Bridge/FireRed"
        ;;
    *) echo "Unknown platform '$platform'" >&2; exit 2 ;;
esac
