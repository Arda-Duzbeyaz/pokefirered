#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
deps=${1:?Specify a directory containing pinned json and sha checkouts}
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
g++ -std=c++17 -Wall -Wextra -Werror -fPIC -shared -pthread \
    -I"$deps/json/single_include" -I"$deps/sha" "$root/common/bridge.cpp" -o "$out/bridge.so"
FIRERED_BRIDGE_SO="$out/bridge.so" python3 "$root/tests/test_bridge.py" -v
