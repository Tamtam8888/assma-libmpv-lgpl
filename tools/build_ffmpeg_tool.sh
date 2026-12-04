#!/usr/bin/env bash
# The separate LGPL ffmpeg / ffprobe build for ASSMA (docs/FFMPEG_HEDEFI_PLANI.md, ASSMA K458).
#
# Run inside the SAME pinned toolchain image as the libmpv build, from the mpv source folder of the SAME mpv commit:
#
#     FF_CONFIGURE="$(python3 tools/ff_profile.py tool --from="$FF_CONFIGURE")" tools/build_ffmpeg_tool.sh <out>
#
# Why the mpv folder: FFmpeg is configured exactly as mpv's recipe (ci/build-mingw64-full.sh, "Building FFmpeg")
# configures it - same compiler environment (ci/build-common.sh), same FF_CONFIGURE handling, same
# --disable-{librav1e,librsvg,openal} - so the decoders are the player's decoders, compiled the same way (K446: the
# waveform must be decoded by the same code that plays the sound). Only what a program build needs differs:
#   --enable-shared --disable-static   (ffmpeg.exe and ffprobe.exe share the DLLs; a user can replace a DLL - LGPL)
#   --enable-ffmpeg --enable-ffprobe --disable-ffplay   (programs; no player)
# FFmpeg is cloned through tools/git-pin-shim, so the commit is the one in pins.lock (the libmpv build's).
set -euo pipefail
out="$(realpath -m "${1:?output folder}")"

: "${FFBUILD_PREFIX:?not running in a FFmpeg-Builds image}"
: "${VARIANT:?not running in a FFmpeg-Builds image}"
[ "$VARIANT" = "lgpl" ] || { echo "not an LGPL toolchain image ($VARIANT)"; exit 1; }

. ./ci/build-common.sh
CFLAGS="${CFLAGS/-I${FFBUILD_PREFIX}\/include/-isystem${FFBUILD_PREFIX}/include}"
CXXFLAGS="${CXXFLAGS/-I${FFBUILD_PREFIX}\/include/-isystem${FFBUILD_PREFIX}/include}"

stage="$PWD/ffmpeg-tool-install"
git clone --depth=1 --recursive --shallow-submodules https://github.com/FFmpeg/FFmpeg.git ffmpeg-tool
pushd ffmpeg-tool
./configure --prefix="$stage" --pkg-config-flags="--static" \
            $FFBUILD_TARGET_FLAGS $FF_CONFIGURE \
            --extra-cflags="$FF_CFLAGS" --extra-cxxflags="$FF_CXXFLAGS" \
            --extra-libs="$FF_LIBS" --extra-ldflags="$FF_LDFLAGS" \
            --extra-ldexeflags="$FF_LDEXEFLAGS" \
            --cc="$CC" --cxx="$CXX" --ar="$AR" --ranlib="$RANLIB" --nm="$NM" \
            --enable-shared --disable-static --disable-doc \
            --enable-ffmpeg --enable-ffprobe --disable-ffplay \
            --disable-{librav1e,librsvg,openal} || { cat ffbuild/config.log | tail -n 200; exit 1; }
make -j"$(nproc)"
make install
popd

mkdir -p "$out"
cp "$stage"/bin/ffmpeg.exe "$stage"/bin/ffprobe.exe "$out/"
cp "$stage"/bin/*.dll "$out/"
# the GCC / winpthread runtime DLLs the programs need, if the toolchain links them dynamically (checked by the
# inventory: every imported DLL must be ours, Windows' own, or listed here)
for dll in $(${FFBUILD_CROSS_PREFIX}objdump -p "$out"/*.exe "$out"/*.dll | sed -n 's/^\s*DLL Name: //p' | sort -u); do
    if [ ! -f "$out/$dll" ]; then
        src="$(${FFBUILD_CROSS_PREFIX}gcc -print-file-name="$dll")"
        if [ -f "$src" ] && [ "$src" != "$dll" ]; then cp "$src" "$out/"; echo "runtime DLL copied: $dll"; fi
    fi
done
ls -la "$out"
