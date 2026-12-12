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
    MGBA_SO="$out/mgba/mgba_libretro.so" VBAM_SO="$deps/vbam/src/libretro/vbam_libretro.so" \
        FIRERED_BRIDGE_SO="$out/bridge.so" python3 "$root/tests/mixed_cores.py" -v
fi
