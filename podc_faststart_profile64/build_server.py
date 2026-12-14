"""Build all performance/reference/profile variants before requesting devices."""
from pathlib import Path
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time

from constants import ROOT as ROOT_PATH, COMMITS, ARTIFACTS, CANN as CANN_PATH, BASELINE_ARTIFACTS
from offline_cache import prepare

ROOT = Path(ROOT_PATH)
CANN = Path(CANN_PATH)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def require_manifest(manifest, branch):
    assert manifest['commit'] == COMMITS[branch]
    assert manifest.get('source_modified', False) is False
    assert manifest.get('source_patch') is None


def main():
    records = []
    for branch in COMMITS:
        task = Path(ARTIFACTS[branch])
        snapshot = task / 'snapshot'
        began = time.monotonic()
        record = dict(branch=branch, commit=COMMITS[branch], pass_=False,
                      source_modified=False, npu_initialized=False)
        log = task / 'host-build.log'
        try:
            task.mkdir(parents=True, exist_ok=True)
            if not snapshot.exists():
                if branch == 'm128':
                    original = Path(BASELINE_ARTIFACTS)
                    old = json.loads((original / 'snapshot/source-manifest.json').read_text())
                    require_manifest(old, branch)
                    shutil.copytree(original / 'snapshot', snapshot, ignore=shutil.ignore_patterns('build', '__pycache__'))
                    ready = json.loads((original / 'jit/prepared.json').read_text())
                    assert sha(next((snapshot / 'deep_gemm').glob('_C*.so'))) == ready['extension_sha256']
                    for entry in ready['entries']:
                        source = original / 'jit/cache' / entry['entry']
                        assert (source / '.committed').is_file() and sha(source / 'kernel.o') == entry['sha256']
                        target = task / 'jit/cache' / entry['entry']
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copytree(source, target, dirs_exist_ok=True)
                else:
                    snapshot.mkdir()
                    with tarfile.open(ROOT / 'faststart-source.tar.gz') as archive:
                        archive.extractall(snapshot, filter='data')
            manifest = json.loads((snapshot / 'source-manifest.json').read_text())
            require_manifest(manifest, branch)
            for name, digest in manifest['files'].items():
                assert sha(snapshot / name) == digest, name
            if branch == 'faststart':
                layout = (snapshot / 'deep_gemm/include/deep_gemm/layout/mega_moe.hpp').read_text()
                for name, value in [('PRE_PACKETS', 8), ('SEND_CORES', 32), ('EXPERTS', 1), ('CHUNKS', 1)]:
                    assert re.search(r'#define DEEP_GEMM_DISPATCH_FAST_' + name + r'\s+' + str(value) + r'(?:\s|$)', layout), name
                record['default_fast_start'] = dict(pre_packets=8, send_cores=32, experts=1, chunks=1)
            if not list((snapshot / 'deep_gemm').glob('_C*.so')):
                record['stage'] = 'host_build'
                cxx = str(CANN / 'tools/hcc/bin/aarch64-target-linux-gnu-g++')
                runtime = subprocess.check_output([cxx, '-print-file-name=libstdc++.so.6'], text=True).strip()
                scratch = ROOT / 'scratch/build'
                scratch.mkdir(parents=True, exist_ok=True)
                env = dict(os.environ, CXX=cxx, MAX_JOBS='4', DG_USE_LOCAL_VERSION='0',
                           PYTHONDONTWRITEBYTECODE='1', TMPDIR=str(scratch), TMP=str(scratch), TEMP=str(scratch),
                           TORCH_EXTENSIONS_DIR=str(scratch / 'torch'), CPATH='/usr/include')
                env['LD_LIBRARY_PATH'] = str(Path(runtime).resolve().parent) + ':' + env.get('LD_LIBRARY_PATH', '')
                with log.open('w') as output:
                    p = subprocess.run([sys.executable, 'setup.py', 'build_ext', '--inplace'], cwd=snapshot,
                                       env=env, stdout=output, stderr=subprocess.STDOUT, timeout=600)
                assert p.returncode == 0, 'Host build failed: ' + str(log)
            record['stage'] = 'offline_device_compile'
            ready = prepare(task, CANN)
            expected = {(bs, False, True, False) for bs in (256, 512, 1024)} | {(bs, False, False, False) for bs in (256, 512, 1024)}
            if branch == 'faststart':
                expected = {(bs, True, True, timer) for bs in (256, 512, 1024) for timer in (False, True)} | {(bs, False, False, False) for bs in (256, 512, 1024)}
            assert {(e['bs'], e['dispatch_urma'], e['combine_urma'], e['timer']) for e in ready['entries'] if 'bs' in e} == expected
            assert len(ready['entries']) == (8 if branch == 'm128' else 11)
            for name, digest in manifest['files'].items():
                assert sha(snapshot / name) == digest, 'Source changed: ' + name
            archive_path = ROOT / (branch + '-prepared.tar.gz')
            with tarfile.open(archive_path, 'w:gz', compresslevel=2) as archive:
                archive.add(snapshot, arcname=branch + '/snapshot', filter=lambda m: None if '/build/' in m.name or '/__pycache__/' in m.name else m)
                archive.add(task / 'jit/prepared.json', arcname=branch + '/jit/prepared.json')
                archive.add(task / 'jit/runtime-cann', arcname=branch + '/jit/runtime-cann')
                for entry in ready['entries']:
                    archive.add(task / 'jit/cache' / entry['entry'], arcname=branch + '/jit/cache/' + entry['entry'])
            unpacked = sum(p.stat().st_size for folder in [snapshot, task / 'jit/cache', task / 'jit/runtime-cann']
                           for p in folder.rglob('*') if p.is_file() and not p.is_symlink()
                           and 'build' not in p.relative_to(folder).parts and '__pycache__' not in p.relative_to(folder).parts)
            record.update(stage='offline_prepared', pass_=True, native_sha256=ready['extension_sha256'],
                          archive_sha256=sha(archive_path), archive_bytes=archive_path.stat().st_size,
                          unpacked_bytes=unpacked, cache_entries=len(ready['entries']))
        except Exception as exc:
            record.update(error_type=type(exc).__name__, error=str(exc)[-1500:])
            paths = [log, task / 'workspace-build.log', task / 'native-cache-key-build.log', *sorted((task / 'jit').glob('offline-*/build.log'))]
            record['first_errors'] = [line[:900] for path in paths if path.is_file() for line in path.read_text(errors='replace').splitlines()
                                      if any(key in line for key in ['error:', 'fatal error:', 'RuntimeError:'])][:6]
        record['seconds'] = round(time.monotonic() - began, 3)
        records.append(record)
        (ROOT / (branch + '-prepare-result.json')).write_text(json.dumps(record, indent=2))
        if not record['pass_']:
            break
    state = dict(stage='faststart_profile64_offline_build', pass_=len(records) == 2 and all(r['pass_'] for r in records),
                 commits=COMMITS, branches=records, npu_initialized=False, resources_reserved=False)
    (ROOT / 'build-state.json').write_text(json.dumps(state, indent=2))
    print(json.dumps(state))
    return 0 if state['pass_'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
