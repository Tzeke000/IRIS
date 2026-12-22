#!/bin/bash
# Build libecho.so (WebRTC AEC3) for the phone, the emulator and this machine (the last one is what test_echo.py measures).
#   ANDROID_NDK=... WORK=<scratch dir> echo/build.sh       needs: git, ninja, meson (pip install meson)
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); out=$here/../app/build; src=$WORK/webrtc-audio-processing
rev=d0569cfa50c1858ee279d77b3fc8870be6902441
[ -d "$src" ] || { git init -q "$src"; git -C "$src" fetch -q --depth 1 https://gitlab.freedesktop.org/pulseaudio/webrtc-audio-processing.git $rev; git -C "$src" checkout -q FETCH_HEAD; }
bin=$ANDROID_NDK/toolchains/llvm/prebuilt/linux-x86_64/bin
cd "$src"
meson subprojects download > /dev/null
build() {  # name, compiler prefix ("" = this machine), where under app/build
  local abi=$1 cxx=c++ dir=$WORK/echo-$1 args=()
  if [ -n "$2" ]; then
    cxx=$bin/$2-clang++
    printf "[binaries]\nc = '%s'\ncpp = '%s'\nar = '%s'\nstrip = '%s'\n[host_machine]\nsystem = 'android'\ncpu_family = '%s'\ncpu = '%s'\nendian = 'little'\n" \
      "$bin/$2-clang" "$cxx" "$bin/llvm-ar" "$bin/llvm-strip" "${abi%%-*}" "${abi%%-*}" > "$dir.txt"
    args=(--cross-file "$dir.txt")
  fi
  [ -f "$dir/build.ninja" ] || meson setup "$dir" . --default-library=static --buildtype=release --wrap-mode=forcefallback "${args[@]}" > "$dir.log"
  ninja -j4 -C "$dir" >> "$dir.log"
  mkdir -p "$out/$3"
  "$cxx" -std=c++17 -O2 -fPIC -shared -DWEBRTC_POSIX $([ -n "$2" ] && echo -DWEBRTC_ANDROID -static-libstdc++ -llog || echo -DWEBRTC_LINUX) \
    -I. -Iwebrtc -Isubprojects/abseil-cpp-20240722.0 "$here/echo.cpp" -o "$out/$3/libecho.so" \
    -Wl,--start-group $(find "$dir" -name '*.a') -Wl,--end-group -Wl,--gc-sections -Wl,-s
}
build aarch64 aarch64-linux-android31 jniLibs/arm64-v8a & a=$!
build x86_64 x86_64-linux-android31 jniLibs/x86_64 & b=$!
build host "" echo-host & c=$!
wait $a; wait $b; wait $c
ls -la "$out"/jniLibs/*/libecho.so "$out"/echo-host/libecho.so
