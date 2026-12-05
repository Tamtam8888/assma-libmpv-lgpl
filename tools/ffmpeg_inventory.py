#!/usr/bin/env python3
"""Inventory and licence gate of the separate ffmpeg / ffprobe build (docs/FFMPEG_HEDEFI_PLANI.md, ASSMA K458).

Run inside the build container from the mpv source folder, after tools/build_ffmpeg_tool.sh:

    python3 tools/ffmpeg_inventory.py --build ffmpeg-tool --out artifact-ffmpeg [--strict]

Why a separate script: tools/inventory.py proves what is inside libmpv-2.dll from meson's link line. FFmpeg's own
build has no meson; its link lines come from ffbuild/config.mak. The evidence here is the same kind:
1. Candidates: every library FFmpeg's configure put on any link line (EXTRALIBS-*, EXTRALIBS, LDFLAGS*, -l...).
2. What is really inside: every DLL and program is linked once more (only the link step, same objects and
   libraries) with -Wl,-Map; the map's "Archive member included" section names every object file the linker took
   from a static library. The original binaries are put back afterwards, byte for byte.
3. Imports: objdump lists the DLLs each delivered file loads at run time. Each must be one of ours (in the package),
   a Windows system DLL, or a toolchain runtime DLL that is in the package and in licences.tsv.
The gate: a GPL, nonfree or unknown library from which the linker took anything stops the release; so does an
import that is none of the three kinds above, and FFmpeg licence switches other than GPL 0 / NONFREE 0.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from inventory import ALLOWED, compiler_dirs, load_table, pkgconfig_index, run, sha256, stem_of  # noqa: E402

# Windows' own DLLs (and the API sets of the universal CRT). Matched case-insensitively against import names.
SYSTEM_DLLS = re.compile(
    r'^(api-ms-win-.*|ext-ms-win-.*|kernel32|kernelbase|user32|gdi32|advapi32|shell32|shlwapi|ole32|oleaut32|'
    r'comdlg32|comctl32|ws2_32|secur32|crypt32|bcrypt|ncrypt|psapi|version|winmm|msvcrt|ucrtbase|ntdll|'
    r'mfplat|mf|mfreadwrite|mfuuid|propsys|d3d9|d3d11|d3d12|dxgi|dxva2|evr|avrt|setupapi|cfgmgr32|imm32|'
    r'dwmapi|uxtheme|vfw32|avicap32|strmiids|ksuser|powrprof|userenv|dbghelp|opengl32|winhttp|wininet|'
    r'iphlpapi|dnsapi|mpr|netapi32|rpcrt4|synchronization|windowscodecs|usp10|dwrite|d2d1|dinput8|hid|ole32|ws2_32)\.dll$', re.IGNORECASE)


def make_vars(config_mak: Path) -> dict:
    """Plain NAME=value lines of ffbuild/config.mak (the file configure writes; no make functions needed here)."""
    out = {}
    for line in config_mak.read_text(errors='replace').splitlines():
        m = re.match(r'^([A-Za-z0-9_\-]+)\s*=\s*(.*)$', line)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def candidate_stems(v: dict) -> list:
    stems = []
    for name, value in v.items():
        if name.startswith(('EXTRALIBS', 'LDFLAGS', 'LDEXEFLAGS', 'LDSOFLAGS', 'SHFLAGS')) or name == 'FFEXTRALIBS':
            for s in re.findall(r'(?:^|\s)-l:?(\S+)', value):
                s = stem_of(s) if s.endswith(('.a', '.lib')) else s
                if s not in stems:
                    stems.append(s)
    return stems


def relink_maps(build: Path, v: dict) -> dict:
    """{binary (relative path): {archive path: members taken}} for every DLL and program FFmpeg built."""
    # only the real, versioned DLLs (avcodec-63.dll); the unversioned names next to them are symlinks that make
    # creates with 'ln -s' - relinking those makes no map (first run b2)
    targets = sorted(str(p.relative_to(build)) for p in build.glob('lib*/*.dll')
                     if not p.is_symlink() and re.search(r'-\d+\.dll$', p.name))
    targets += [t for t in ('ffmpeg_g.exe', 'ffprobe_g.exe') if (build / t).is_file()]
    result = {}
    for target in targets:
        path = build / target
        mapf = build / (target + '.inventory.map')
        backup = build / (target + '.inventory-backup')
        original = sha256(path)
        os.replace(path, backup)
        try:
            flag = 'LDEXEFLAGS' if target.endswith('.exe') else 'LDSOFLAGS'
            # only this one link step runs again (make sees every object up to date); the map is the only extra
            subprocess.run(['make', '-C', str(build), target, f'{flag}={v.get(flag, "")} -Wl,-Map={mapf}'],
                           check=True, capture_output=True, text=True)
        except subprocess.CalledProcessError as e:
            raise SystemExit(f'ffmpeg_inventory: relink of {target} failed:\n{e.stdout[-2000:]}\n{e.stderr[-2000:]}')
        finally:
            if path.exists():
                path.unlink()
            os.replace(backup, path)
        assert sha256(path) == original, f'{target} changed during the inventory'
        if not mapf.is_file():
            raise SystemExit(f'ffmpeg_inventory: relinking {target} wrote no map file ({mapf.name})')
        members = {}
        text = mapf.read_text(errors='replace')
        for line in text.split('Archive member included', 1)[-1].splitlines():
            if line.startswith(('Discarded input sections', 'Memory Configuration', 'Allocating common symbols')):
                break
            m = re.match(r'^(\S.*?\.(?:a|lib))\(', line)
            if m:
                p = m.group(1)
                p = os.path.realpath(p if os.path.isabs(p) else build / p)
                members[p] = members.get(p, 0) + 1
        result[target] = members
        print(f'ffmpeg_inventory: {target}: {sum(members.values())} members from {len(members)} static libraries')
    return result


def imports(files: list, objdump: str) -> dict:
    out = {}
    for f in files:
        text = run(objdump, '-p', str(f))
        out[f.name] = sorted(set(re.findall(r'^\s*DLL Name:\s*(\S+)', text, flags=re.MULTILINE)))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--build', required=True, help='the FFmpeg build folder (ffmpeg-tool)')
    ap.add_argument('--out', required=True, help='the package folder (ffmpeg.exe, ffprobe.exe, DLLs)')
    ap.add_argument('--strict', action='store_true')
    args = ap.parse_args()
    build, out = Path(args.build).resolve(), Path(args.out).resolve()
    prefix = os.environ.get('FFBUILD_PREFIX', '/opt/ffbuild')
    table = load_table()
    problems = []

    # licence switches
    config_h = (build / 'config.h').read_text(errors='replace')
    switches = dict(re.findall(r'^#define CONFIG_(GPL|NONFREE|VERSION3) (\d)', config_h, flags=re.MULTILINE))
    if switches.get('GPL') != '0' or switches.get('NONFREE') != '0':
        problems.append(f'FFmpeg licence switches: {switches}')
    configuration = re.search(r'#define FFMPEG_CONFIGURATION "(.*)"', config_h)

    v = make_vars(build / 'ffbuild' / 'config.mak')
    stems = candidate_stems(v)
    maps = relink_maps(build, v)
    taken = {}
    for members in maps.values():
        for path, n in members.items():
            taken[path] = taken.get(path, 0) + n

    toolchain = [os.path.realpath(d) for d in compiler_dirs()]
    search = [os.path.join(prefix, 'lib')] + toolchain
    by_stem, _ = pkgconfig_index(prefix)
    libs = []
    for stem in stems:
        path = ''
        for d in search:
            for cand in (f'lib{stem}.a', f'lib{stem}.dll.a', f'{stem}.lib', f'lib{stem}.lib'):
                if os.path.isfile(os.path.join(d, cand)):
                    path = os.path.realpath(os.path.join(d, cand))
                    break
            if path:
                break
        origin = ('not found' if not path else 'image library' if path.startswith(os.path.realpath(prefix))
                  else 'toolchain' if any(path.startswith(t.rstrip('/') + '/') for t in toolchain) else 'other')
        entry = table.get(stem)
        if entry is None and origin == 'toolchain':
            entry = {'licence': 'mingw-w64 import library / CRT (public domain, ZPL)', 'class': 'system',
                     'project': 'mingw-w64', 'source': 'toolchain'}
        entry = entry or {'licence': '?', 'class': 'unknown', 'project': '?', 'source': '?'}
        n = taken.get(path, 0)
        pkg = by_stem.get(stem)
        lib = {'stem': stem, 'file': path, 'origin': origin, 'members_taken': n,
               'inside': bool(n) or path.endswith('.dll.a'), 'pkgconfig': f'{pkg[0]} {pkg[1]}' if pkg else '',
               **entry}
        if lib['class'] not in ALLOWED:
            if path.endswith('.a') and not path.endswith('.dll.a') and n == 0:
                lib['note'] = 'on a link line, but the linker took nothing from it (map files): not inside'
            else:
                problems.append(f"linked library {stem} ({path or 'not found'}): {lib['licence']} [{lib['class']}]")
        libs.append(lib)

    # static archives that gave objects but are not on any -l (FFmpeg's own libs are DLLs, so expect none)
    known = {l['file'] for l in libs}
    for path, n in sorted(taken.items()):
        if path not in known and not path.startswith(str(build)):
            stem = stem_of(path)
            entry = table.get(stem)
            # the mingw-w64 CRT / import libraries of the cross toolchain's sysroot (libmsvcrt.a, ...): first run b3 found
            # them outside the compiler's search list, so they need their own rule (same licence as the other import libs)
            if entry is None and ('/sysroot/' in path or path.startswith('/opt/ct-ng/')):
                entry = {'licence': 'mingw-w64 import library / CRT (public domain, ZPL)', 'class': 'system',
                         'project': 'mingw-w64', 'source': 'toolchain'}
            entry = entry or {'licence': '?', 'class': 'unknown', 'project': '?', 'source': '?'}
            libs.append({'stem': stem, 'file': path, 'origin': 'other', 'members_taken': n, 'inside': True,
                         'pkgconfig': '', **entry})
            if entry['class'] not in ALLOWED:
                problems.append(f"library {stem} ({path}) is inside but {entry['licence']} [{entry['class']}]")

    # the profile (tools/ff_profile.py tool): the linker must have taken nothing from a library the profile removes
    link_check = []
    report_file = os.environ.get('FF_PROFILE_REPORT', '')
    if report_file and os.path.isfile(report_file):
        for stem in json.loads(Path(report_file).read_text()).get('must_not_link', []):
            hit = next((l for l in libs if l['stem'] == stem), None)
            n = hit['members_taken'] if hit else 0
            link_check.append({'stem': stem, 'on_link_line': bool(hit), 'members_taken': n})
            if n:
                problems.append(f'{stem}: removed by the profile, but the linker took {n} objects from it')

    # delivered files and their run-time imports
    files = sorted(p for p in out.iterdir() if p.suffix.lower() in ('.exe', '.dll'))
    ours = {p.name.lower() for p in files}
    objdump = os.environ.get('FFBUILD_CROSS_PREFIX', '') + 'objdump'
    imp = imports(files, objdump)
    runtime = []
    for name, dlls in imp.items():
        for d in dlls:
            low = d.lower()
            if SYSTEM_DLLS.match(low):
                continue
            if low in ours:
                stem = stem_of(low[:-4] + '.a')
                if not re.match(r'^(av|sw|postproc)', low):
                    stem_key = re.sub(r'(_seh|_sjlj|_dw2)?-\d+$', '', stem)
                    entry = table.get(stem_key)
                    runtime.append({'dll': d, 'licence': entry['licence'] if entry else '?',
                                    'class': entry['class'] if entry else 'unknown'})
                    if not entry or entry['class'] not in ALLOWED:
                        problems.append(f'{name} loads {d}: not in licences.tsv as an allowed library')
                continue
            problems.append(f'{name} loads {d}: neither ours, nor a Windows DLL, nor in the package')
    if any(re.match(r'^postproc', p.name.lower()) for p in files):
        problems.append('postproc DLL in the package (GPL)')
    runtime = [dict(t) for t in {tuple(sorted(r.items())) for r in runtime}]

    manifest = {
        'name': os.environ.get('NAME', ''),
        'files': [{'name': p.name, 'sha256': sha256(p), 'bytes': p.stat().st_size} for p in files],
        'ffmpeg_commit': run('git', '-C', str(build), 'rev-parse', 'HEAD'),
        'ffmpeg_version': run(str(build / 'ffbuild' / 'version.sh'), str(build)) if (build / 'ffbuild' / 'version.sh').exists() else '',
        'configuration': configuration.group(1) if configuration else '',
        'licence_switches': switches,
        'mpv_commit': run('git', 'rev-parse', 'HEAD'),
        'image': os.environ.get('IMAGE', ''),
        'ffbuilds_revision': os.environ.get('FFBUILDS_REVISION', ''),
        'workflow_run': (f"{os.environ.get('GITHUB_SERVER_URL', '')}/{os.environ.get('GITHUB_REPOSITORY', '')}"
                         f"/actions/runs/{os.environ.get('GITHUB_RUN_ID', '')}"),
        'linked_libraries': libs,
        'runtime_dlls': runtime,
        'profile_link_check': link_check,
        'imports': imp,
        'problems': problems,
    }
    (out / 'MANIFEST.json').write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + '\n')

    md = [f"# Inventory: {manifest['name']}", '',
          f"FFmpeg `{manifest['ffmpeg_commit']}` ({manifest['ffmpeg_version']}), built with the recipe environment of "
          f"mpv `{manifest['mpv_commit']}`; licence switches {switches}.", '',
          '## Delivered files', '', '| file | SHA-256 | bytes |', '|---|---|---|']
    md += [f"| {f['name']} | `{f['sha256']}` | {f['bytes']} |" for f in manifest['files']]
    md += ['', '## Libraries on the link lines', '',
           'members = object files the linker took (map files); a library with 0 is not inside any file.', '',
           '| library | licence | class | origin | members | pkg-config | note |', '|---|---|---|---|---|---|---|']
    md += [f"| {l['stem']} | {l['licence']} | {l['class']} | {l['origin']} | {l['members_taken']} | "
           f"{l['pkgconfig']} | {l.get('note', '')} |" for l in libs]
    if link_check:
        md += ['', '## Removed by the profile: nothing taken from them', '', '| library | on a link line | members |',
               '|---|---|---|']
        md += [f"| {c['stem']} | {c['on_link_line']} | {c['members_taken']} |" for c in link_check]
    md += ['', '## Run-time imports', '']
    md += [f"- **{n}**: {', '.join(d)}" for n, d in imp.items()]
    md += ['', '## Gate', '', '**passed**' if not problems else '**FAILED**', '']
    md += [f'- {p}' for p in problems]
    (out / 'INVENTORY.md').write_text('\n'.join(md) + '\n')
    print('\n'.join(md))
    if problems and args.strict:
        print('ffmpeg_inventory: licence gate FAILED', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
