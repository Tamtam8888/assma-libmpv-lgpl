#!/usr/bin/env python3
"""Component checks of the ffmpeg tool build (docs/FFMPEG_HEDEFI_PLANI.md §4, ASSMA K458).

    python3 tools/tool_components.py --ffmpeg ffmpeg-tool --s2-profile ref/PROFILE.json --report /tmp/ff_profile.json \
        --out artifact-ffmpeg

Reads what was really built (ffmpeg-tool/config_components.h, config.h) and checks:
- licence switches: CONFIG_GPL 0, CONFIG_NONFREE 0;
- programs: ffmpeg and ffprobe built, ffplay not;
- the player's components: decoders, demuxers, filters, hwaccels, parsers, bitstream filters are IDENTICAL to the
  S2 libmpv release (its PROFILE.json, "components") - the waveform is decoded by the code that plays the sound;
- the allow-lists (tools/ff_profile.py TOOL_*): encoders, muxers and protocols are exactly the listed ones.
Writes TOOL-CHECKS.md and TOOL-CHECKS.json into --out; exit status 1 if a check failed.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ff_components import KINDS, components, configuration  # noqa: E402
from ff_profile import TOOL_ENCODERS, TOOL_MUXERS, TOOL_PROTOCOLS  # noqa: E402

SAME_AS_PLAYER = ['DECODER', 'DEMUXER', 'FILTER', 'HWACCEL', 'PARSER', 'BSF']


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--ffmpeg', required=True, help='the configured / built FFmpeg source folder')
    ap.add_argument('--s2-profile', required=True, help="PROFILE.json of the S2 libmpv release")
    ap.add_argument('--s2-name', default='', help='name of that S2 release (recorded)')
    ap.add_argument('--report', required=True, help='JSON written by ff_profile.py --report')
    ap.add_argument('--out', required=True)
    a = ap.parse_args()
    ff = Path(a.ffmpeg)
    build = components(ff / 'config_components.h')
    config_h = (ff / 'config.h').read_text(errors='replace')
    s2 = json.loads(Path(a.s2_profile).read_text())
    player = s2['components']
    res = []

    def add(gate, ok, text, items=()):
        res.append({'gate': gate, 'result': 'pass' if ok else 'fail', 'text': text, 'items': sorted(items)})

    sw = dict(re.findall(r'^#define CONFIG_(GPL|NONFREE|VERSION3) (\d)$', config_h, re.MULTILINE))
    add('licence', sw.get('GPL') == '0' and sw.get('NONFREE') == '0', f'CONFIG_GPL {sw.get("GPL")}, '
        f'CONFIG_NONFREE {sw.get("NONFREE")}, CONFIG_VERSION3 {sw.get("VERSION3")}')
    progs = dict(re.findall(r'^#define CONFIG_(FFMPEG|FFPROBE|FFPLAY) (\d)$', config_h, re.MULTILINE))
    add('programs', progs == {'FFMPEG': '1', 'FFPROBE': '1', 'FFPLAY': '0'}, f'programs {progs}')
    for kind in SAME_AS_PLAYER:
        gone = set(player[kind]) - set(build[kind])
        added = set(build[kind]) - set(player[kind])
        add('same as player', not gone and not added,
            f'{kind.lower()}s: {len(build[kind])}, identical to the S2 libmpv release' if not gone and not added
            else f'{kind.lower()}s differ from the S2 libmpv release',
            {f'-{x}' for x in gone} | {f'+{x}' for x in added})
    for kind, allow in (('ENCODER', TOOL_ENCODERS), ('MUXER', TOOL_MUXERS), ('PROTOCOL', TOOL_PROTOCOLS)):
        got = set(build[kind])
        ok = got == set(allow)
        add('allow-list', ok, f"{kind.lower()}s: exactly {', '.join(sorted(allow))}" if ok
            else f'{kind.lower()}s are not the allow-list', {f'-{x}' for x in set(allow) - got} |
            {f'+{x}' for x in got - set(allow)})
    out = {
        'profile': json.loads(Path(a.report).read_text()),
        'configuration': configuration(ff / 'config.h'),
        'player_release': a.s2_name,
        'counts': {k: len(v) for k, v in build.items()},
        'components': build,
        'checks': res,
        'result': 'fail' if any(c['result'] == 'fail' for c in res) else 'pass',
    }
    L = ['# ffmpeg tool - component checks (K458)', '', f"Result: **{out['result']}**", '',
         f"- Configure line: `{out['configuration']}`",
         f"- Player components compared with: `{a.s2_name}` (PROFILE.json)", '',
         '| gate | result | check | items |', '|---|---|---|---|']
    for c in res:
        items = ', '.join(c['items'][:40]) + (f" … (+{len(c['items']) - 40})" if len(c['items']) > 40 else '')
        L.append(f"| {c['gate']} | {c['result'].upper()} | {c['text']} | {items} |")
    L += ['', '| kind | count |', '|---|---|'] + [f'| {k.lower()} | {len(build[k])} |' for k in KINDS] + ['']
    o = Path(a.out)
    o.mkdir(parents=True, exist_ok=True)
    (o / 'TOOL-CHECKS.json').write_text(json.dumps(out, indent=2) + '\n', encoding='utf-8')
    (o / 'TOOL-CHECKS.md').write_text('\n'.join(L), encoding='utf-8')
    print('\n'.join(L))
    return 0 if out['result'] == 'pass' else 1


if __name__ == '__main__':
    sys.exit(main())
