#!/usr/bin/env python3
"""Decode parity: ffmpeg.exe (tool build) and libmpv (the player) give the same audio, at the same place
(docs/FFMPEG_HEDEFI_PLANI.md §4.3, ASSMA K446 / K458).

Why: ASSMA plays sound with libmpv but draws the waveform and writes WAV files from ffmpeg.exe's output. This test
proves the two agree: for every test file the player's audio (decode_probe.exe + libmpv-2.dll, ao=pcm, float) and
the tool's audio (ffmpeg.exe, the command ASSMA uses) are compared
  - where the click is (tools/make_timing_media.sh files: one click at 1.000 s of the audio; the player pads a late
    audio start with silence, so its sample 0 is time 0 of the file - the tool must do the same),
  - and how far the samples differ over the length both have (max |a-b|; 0 means the same decoder output).
Both run under Wine in the same toolchain image.

    parity_test.py --probe decode_probe.exe --dll libmpv-2.dll --ffmpeg "wine ffmpeg.exe" --media M --out OUT [--strict]
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from timing_test import CASES, read_float_wav  # noqa: E402

# ASSMA K467: the player's audio graph starts with the same aresample=async=1:first_pts=0 as the tool. Without it libmpv
# plays the samples back to back: a late audio start or a hole in the audio is closed up, and the sound after it is heard
# early until the video catches up (b4: 0.5 s at the start, 0.5 s after a hole). With it, player = tool = file timestamps.
AF_PLAYER = 'lavfi=[aresample=async=1:first_pts=0,aformat=sample_fmts=flt]'
TOOL_ARGS = ['-map', '0:a:0', '-af', 'aresample=async=1:first_pts=0', '-c:a', 'pcm_f32le', '-f', 'wav']


def peak(samples, channels):
    mono = samples[0::channels] if channels > 1 else samples
    return (max(range(len(mono)), key=lambda i: abs(mono[i])) if len(mono) else -1), mono


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--probe', required=True)
    ap.add_argument('--dll', required=True)
    ap.add_argument('--ffmpeg', required=True)
    ap.add_argument('--media', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--strict', action='store_true')
    args = ap.parse_args()
    out = Path(args.out).resolve()
    work = out / 'probe'
    shutil.rmtree(work, ignore_errors=True)
    (work / 'media').mkdir(parents=True)
    shutil.copy2(args.probe, work / 'decode_probe.exe')
    shutil.copy2(args.dll, work / 'libmpv-2.dll')
    ffmpeg = shlex.split(args.ffmpeg)
    rows = []
    for name, (want, tol) in CASES.items():
        src = Path(args.media) / name
        row = {'file': name, 'expected': want}
        if not src.is_file():
            rows.append({**row, 'result': 'missing'})
            continue
        shutil.copy2(src, work / 'media' / name)
        (work / 'out.wav').unlink(missing_ok=True)
        p = subprocess.run(['wine', './decode_probe.exe', f'media\\{name}', AF_PLAYER, '', 'out.wav'],
                           cwd=work, capture_output=True, text=True, timeout=300,
                           env={**os.environ, 'WINEDEBUG': '-all'})
        tool_wav = out / (name + '.tool.wav')
        t = subprocess.run(ffmpeg + ['-hide_banner', '-loglevel', 'error', '-nostdin', '-y', '-i', str(src)]
                           + TOOL_ARGS + [str(tool_wav)], capture_output=True, text=True)
        try:
            pc, prate, ps = read_float_wav(work / 'out.wav')
            tc, trate, ts = read_float_wav(tool_wav)
        except (ValueError, OSError) as e:
            rows.append({**row, 'result': 'error',
                         'detail': f'{e}; probe: {p.stdout[-300:]} {p.stderr[-200:]}; ffmpeg: {t.stderr[-300:]}'})
            continue
        ppk, pm = peak(ps, pc)
        tpk, tm = peak(ts, tc)
        n = min(len(pm), len(tm))
        diff = max((abs(pm[i] - tm[i]) for i in range(n)), default=0.0)
        same_place = ppk == tpk and prate == trate
        rows.append({**row, 'player_click': ppk, 'tool_click': tpk, 'player_rate': prate, 'tool_rate': trate,
                     'player_samples': len(pm), 'tool_samples': len(tm), 'max_abs_diff': round(diff, 7),
                     'result': 'ok' if same_place and diff <= 1e-6 else ('same place' if same_place else 'FAIL')})
        tool_wav.unlink(missing_ok=True)

    bad = [r for r in rows if r['result'] not in ('ok', 'same place')]
    md = ['# Decode parity: ffmpeg.exe (tool) vs libmpv (player)', '',
          f'Player: decode_probe.exe + libmpv-2.dll, ao=pcm, af `{AF_PLAYER}`. '
          f"Tool: `ffmpeg -i <file> {' '.join(TOOL_ARGS)} <out>`.", '',
          'ok = click on the same sample and the samples equal (max |diff| ≤ 1e-6); same place = click on the same '
          'sample, samples differ a little (rounding in a converter); FAIL = the click is somewhere else.', '',
          '| file | expected | player click | tool click | player / tool samples | max abs diff | result |',
          '|---|---|---|---|---|---|---|']
    for r in rows:
        md.append(f"| {r['file']} | {r['expected']} | {r.get('player_click', '-')} | {r.get('tool_click', '-')} | "
                  f"{r.get('player_samples', '-')} / {r.get('tool_samples', '-')} | {r.get('max_abs_diff', '-')} | "
                  f"{r['result']} {r.get('detail', '')} |")
    md += ['', f"**{'passed' if not bad else 'FAILED'}**", '']
    (out / 'PARITY-TEST.md').write_text('\n'.join(md))
    (out / 'PARITY-TEST.json').write_text(json.dumps(rows, indent=2) + '\n')
    print('\n'.join(md))
    return 1 if bad and args.strict else 0


if __name__ == '__main__':
    sys.exit(main())
