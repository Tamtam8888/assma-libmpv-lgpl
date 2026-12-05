#!/usr/bin/env python3
"""Timing test of the ffmpeg tool build (docs/FFMPEG_HEDEFI_PLANI.md §5, ASSMA K287 / K458).

Why: ASSMA draws the waveform and writes extracted audio from ffmpeg.exe's output, while the player (libmpv) plays
the same file. If the two disagree about where sample 0 is, the waveform is shifted against the sound - exactly
the kind of error that is invisible until a subtitle is timed by eye. Every test file has one click at 1.000 s of
its audio (tools/make_timing_media.sh); some start their audio 0.500 s after the video. The file is extracted with
the command ASSMA will use:

    ffmpeg -copyts -i <file> -map 0:a:0 -af aresample=48000:async=1:first_pts=<file start time × 48000> -c:a pcm_f32le -f wav <out>

Sample 0 of the WAV must be time 0 of the FILE (its start time over all streams, what the player calls 0), not the
first sample of the audio: ffmpeg alone measures time from the streams it reads, so reading only the audio of a
transport stream whose audio starts 0.5 s after the video would lose the 0.5 s. Hence -copyts and first_pts = the
file's start time (from ffprobe) in samples - ASSMA K468.

The click must land on the expected sample: 48000, or 72000 when the audio starts 0.5 s late (the gap before
the audio is filled with silence, so sample 0 of the WAV is time 0 of the file, as in the player), or 96000 when a
0.5 s hole sits before the click (the hole stays silence; SE issue #15385's 0.7 s shift is this kind of error).
Lossless sources must hit the sample exactly; a lossy codec (AAC) may move the peak by a few samples.

    timing_test.py --ffmpeg "wine ffmpeg.exe" --ffprobe "wine ffprobe.exe" --media <folder> --out <folder> [--strict]
"""
from __future__ import annotations

import argparse
import json
import shlex
import struct
import subprocess
import sys
from array import array
from pathlib import Path

# file -> (expected click sample, tolerance in samples)
CASES = {
    'click_pcm24.wav': (48000, 0),
    'click_f32.wav': (48000, 0),
    'click_pcm24.mov': (48000, 0),
    'click_delay500_pcm24.mov': (72000, 0),
    'click_delay500_flac.mkv': (72000, 0),
    'click_aac.mp4': (48000, 4),
    'click_gap500_flac.mkv': (96000, 0),
    'click_delay500_mp2.ts': (72000, 2),
}


def read_float_wav(path: Path) -> tuple[int, int, array]:
    data = path.read_bytes()
    if data[:4] != b'RIFF' or data[8:12] != b'WAVE':
        raise ValueError('not a WAV file')
    pos, fmt, samples = 12, None, None
    while pos + 8 <= len(data):
        cid, size = data[pos:pos + 4], struct.unpack('<I', data[pos + 4:pos + 8])[0]
        body = data[pos + 8:pos + 8 + size]
        if cid == b'fmt ':
            tag, channels, rate = struct.unpack('<HHI', body[:8])
            bits = struct.unpack('<H', body[14:16])[0]
            if tag == 0xFFFE:
                tag = struct.unpack('<H', body[24:26])[0]
            fmt = (tag, channels, rate, bits)
        elif cid == b'data':
            samples = array('f')
            samples.frombytes(body[:len(body) // 4 * 4])
        pos += 8 + size + (size & 1)
    if not fmt or samples is None or fmt[0] != 3 or fmt[3] != 32:
        raise ValueError(f'expected 32-bit float WAV, got {fmt}')
    return fmt[1], fmt[2], samples


def file_start(ffprobe: list, path: Path) -> float:
    """The file's start time over all streams (format start_time) - the player's time 0."""
    r = subprocess.run(ffprobe + ['-v', 'error', '-show_entries', 'format=start_time', '-of', 'csv=p=0', str(path)],
                       capture_output=True, text=True)
    try:
        return float(r.stdout.strip().splitlines()[0].strip().rstrip(','))
    except (ValueError, IndexError):
        return 0.0


def extract_args(ffprobe: list, src: Path) -> list:
    """ASSMA's extraction command (K467 / K468), everything before the output path."""
    first = round(file_start(ffprobe, src) * 48000)
    return ['-hide_banner', '-loglevel', 'error', '-nostdin', '-y', '-copyts', '-i', str(src), '-map', '0:a:0',
            '-af', f'aresample=48000:async=1:first_pts={first}', '-c:a', 'pcm_f32le', '-f', 'wav']


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--ffmpeg', required=True, help='command that runs ffmpeg (may contain "wine ...")')
    ap.add_argument('--ffprobe', required=True, help='command that runs ffprobe')
    ap.add_argument('--media', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--strict', action='store_true', help='exit 1 when a case fails')
    args = ap.parse_args()
    media, out = Path(args.media), Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    cmd = shlex.split(args.ffmpeg)
    probe = shlex.split(args.ffprobe)
    rows = []
    for name, (want, tol) in CASES.items():
        src = media / name
        row = {'file': name, 'expected': want, 'tolerance': tol}
        if not src.is_file():
            row.update(result='missing', detail='test file was not made')
            rows.append(row)
            continue
        wav = out / (name + '.wav')
        run = subprocess.run(cmd + extract_args(probe, src) + [str(wav)], capture_output=True, text=True)
        if run.returncode != 0 or not wav.is_file():
            row.update(result='error', detail=(run.stderr or '')[-400:])
            rows.append(row)
            continue
        try:
            channels, rate, s = read_float_wav(wav)
        except ValueError as e:
            row.update(result='error', detail=str(e))
            rows.append(row)
            continue
        mono = s[0::channels] if channels > 1 else s
        peak = max(range(len(mono)), key=lambda i: abs(mono[i])) if len(mono) else -1
        delta = peak - want
        row.update(rate=rate, channels=channels, length=len(mono), peak=peak, delta=delta,
                   peak_value=round(abs(mono[peak]), 4) if peak >= 0 else 0,
                   result='ok' if rate == 48000 and abs(delta) <= tol else 'FAIL')
        rows.append(row)
        wav.unlink()

    failed = [r for r in rows if r['result'] != 'ok']
    md = ['# Timing test (ffmpeg tool build)', '',
          'Command: `ffmpeg -copyts -i <file> -map 0:a:0 -af aresample=48000:async=1:first_pts=<file start × 48000> -c:a pcm_f32le -f wav <out>`',
          '', '| file | expected sample | click found at | difference | tolerance | result |', '|---|---|---|---|---|---|']
    for r in rows:
        md.append(f"| {r['file']} | {r['expected']} | {r.get('peak', '-')} | {r.get('delta', '-')} | "
                  f"±{r['tolerance']} | {r['result']} {r.get('detail', '')} |")
    md += ['', f"**{'passed' if not failed else 'FAILED'}** ({len(rows) - len(failed)}/{len(rows)})", '']
    (out / 'TIMING-TEST.md').write_text('\n'.join(md))
    (out / 'TIMING-TEST.json').write_text(json.dumps(rows, indent=2) + '\n')
    print('\n'.join(md))
    return 1 if failed and args.strict else 0


if __name__ == '__main__':
    sys.exit(main())
