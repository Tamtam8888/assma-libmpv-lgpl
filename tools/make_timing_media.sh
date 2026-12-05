#!/usr/bin/env bash
# Test files for the timing test of the ffmpeg tool build (docs/FFMPEG_HEDEFI_PLANI.md §5, ASSMA K287 / K458).
# Each file holds ONE click (a single sample at 0.9) at exactly 1.000 s of its audio; some files start their audio
# 0.500 s after the video, one has a 0.500 s hole in the middle of its audio. Made fresh on the CI runner with the runner's own ffmpeg; nothing downloaded, nothing
# released. timing_test.py knows where the click must land after extraction.
#
#   make_timing_media.sh <output folder>
set -eu
out="${1:?output folder}"
mkdir -p "$out"
V="-f lavfi -i testsrc2=size=320x180:rate=25:duration=3"
CLICK="-f lavfi -i aevalsrc=if(eq(n\,48000)\,0.9\,0):s=48000:d=3:c=mono"
f() { ffmpeg -hide_banner -loglevel error -y "$@"; }
f $CLICK -c:a pcm_s24le "$out/click_pcm24.wav"
f $CLICK -c:a pcm_f32le "$out/click_f32.wav"
f $V $CLICK -map 0:v -map 1:a -c:v mpeg4 -q:v 5 -c:a pcm_s24le "$out/click_pcm24.mov"
f $V -itsoffset 0.5 $CLICK -map 0:v -map 1:a -c:v mpeg4 -q:v 5 -c:a pcm_s24le "$out/click_delay500_pcm24.mov"
f $V -itsoffset 0.5 $CLICK -map 0:v -map 1:a -c:v mpeg4 -q:v 5 -c:a flac "$out/click_delay500_flac.mkv"
f $V $CLICK -map 0:v -map 1:a -c:v mpeg4 -q:v 5 -c:a aac -b:a 256k "$out/click_aac.mp4"
# a 0.5 s hole in the middle of the audio (timestamps jump at 1.0 s), click at 1.5 s of the audio content:
# the hole must stay a hole (silence), so the click lands at 2.0 s
CLICK2="-f lavfi -i aevalsrc=if(eq(n\\,72000)\\,0.9\\,0):s=48000:d=3:c=mono"
f $V $CLICK2 -map 0:v -map 1:a -af "asetpts=PTS+if(gte(PTS*TB\\,1)\\,0.5\\,0)/TB" -c:v mpeg4 -q:v 5 -c:a flac \
  "$out/click_gap500_flac.mkv"
# a broadcast-style transport stream: the streams start at ~1.4 s (not 0) and the audio 0.5 s after the video. ffmpeg
# alone measures time from the first sample of the streams it reads - reading only the audio, the 0.5 s would be lost
# (found 05.12: the extraction command must use the file's start time, see timing_test.py)
f $V -itsoffset 0.5 $CLICK -map 0:v -map 1:a -c:v mpeg2video -q:v 4 -c:a mp2 -b:a 256k -f mpegts "$out/click_delay500_mp2.ts"
ls -l "$out"
