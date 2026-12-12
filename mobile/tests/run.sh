#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
deps=${1:?Specify a directory containing pinned json and sha checkouts}
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
g++ -std=c++17 -Wall -Wextra -Werror -fPIC -shared -pthread \
    -I"$deps/json/single_include" -I"$deps/sha" "$root/common/bridge.cpp" -o "$out/bridge.so"
FIRERED_BRIDGE_SO="$out/bridge.so" python3 "$root/tests/test_bridge.py" -v
if [[ ${2:-} == --mixed-cores ]]; then
    cmake -S "$deps/mgba" -B "$out/mgba" -DBUILD_LIBRETRO=ON -DBUILD_SHARED=OFF \
        -DBUILD_QT=OFF -DBUILD_SDL=OFF -DBUILD_GL=OFF -DBUILD_GLES2=OFF -DBUILD_GLES3=OFF \
        -DDISABLE_DEPS=ON -DBUILD_LTO=OFF -DCMAKE_POLICY_VERSION_MINIMUM=3.5 -DCMAKE_BUILD_TYPE=Release
    cmake --build "$out/mgba" --target mgba_libretro --parallel 4
    make -C "$deps/vbam/src/libretro" -j4
    export MGBA_SO="$out/mgba/mgba_libretro.so" VBAM_SO="$deps/vbam/src/libretro/vbam_libretro.so"
    export FIRERED_BRIDGE_SO="$out/bridge.so"
    python3 "$root/tests/mixed_cores.py" -v
    if [[ -n ${ANDROID_BRIDGE_DIR:-} ]]; then
        # Pin the two files to the version in the deployed Android APK (abb7702).
        test "$(git hash-object "$ANDROID_BRIDGE_DIR/bridge.cpp")" = c60dee301642db88ebbd4515844e84f5cf8193f2
        test "$(git hash-object "$ANDROID_BRIDGE_DIR/bridge.h")" = c5699b80206ed865a42a9e278f97e9a385114b76
        g++ -std=c++17 -Wall -Wextra -Werror -fPIC -shared -pthread \
            -I"$deps/json/single_include" -I"$deps/sha" "$ANDROID_BRIDGE_DIR/bridge.cpp" -o "$out/android.so"
        ANDROID_SO="$out/android.so" python3 "$root/tests/deployed_android.py"
    fi
fi
