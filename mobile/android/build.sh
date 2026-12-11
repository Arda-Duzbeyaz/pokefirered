#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
out=${1:?Specify a prepared Android build directory}
out=$(cd "$out" && pwd)
sdk=${ANDROID_SDK_ROOT:-${ANDROID_HOME:?Android SDK is required}}
ndk=${FIRERED_NDK:-$sdk/ndk/27.2.12479018}
cmake="$sdk/cmake/3.22.1/bin/cmake"
for abi in arm64-v8a x86_64; do
    "$cmake" -S "$out/mgba" -B "$out/mgba-$abi" -G Ninja \
        -DCMAKE_MAKE_PROGRAM="$sdk/cmake/3.22.1/bin/ninja" \
        -DCMAKE_TOOLCHAIN_FILE="$ndk/build/cmake/android.toolchain.cmake" \
        -DANDROID_ABI="$abi" -DANDROID_PLATFORM=android-23 \
        -DCMAKE_SHARED_LINKER_FLAGS=-Wl,-z,max-page-size=16384 \
        -DCMAKE_BUILD_TYPE=Release -DBUILD_LIBRETRO=ON -DBUILD_QT=OFF -DBUILD_SDL=OFF \
        -DBUILD_GL=OFF -DBUILD_GLES2=OFF -DBUILD_GLES3=OFF -DBUILD_SHARED=OFF -DDISABLE_DEPS=ON
    "$cmake" --build "$out/mgba-$abi" --target mgba_libretro --parallel
    install -Dm644 "$out/mgba-$abi/mgba_libretro.so" \
        "$out/libretrodroid/app/src/main/jniLibs/$abi/libmgba_libretro_android.so"
done
install -Dm644 "$out/libretrodroid/LICENSE" "$out/libretrodroid/app/src/main/assets/licenses/LibretroDroid.txt"
install -Dm644 "$out/libretrodroid/libretrodroid/src/main/cpp/oboe/LICENSE" \
    "$out/libretrodroid/app/src/main/assets/licenses/Oboe.txt"
install -Dm644 "$out/mgba/LICENSE" "$out/libretrodroid/app/src/main/assets/licenses/mGBA.txt"
install -Dm644 "$out/json/LICENSE.MIT" "$out/libretrodroid/app/src/main/assets/licenses/nlohmann.txt"
install -Dm644 "$out/sha/LICENSE" "$out/libretrodroid/app/src/main/assets/licenses/PicoSHA2.txt"
install -Dm644 "$root/common/LICENSE" "$out/libretrodroid/app/src/main/assets/licenses/FireRedLink.txt"
cd "$out/libretrodroid"
./gradlew --no-daemon :app:assembleDebug
