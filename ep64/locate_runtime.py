import concurrent.futures
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys

from preflight import Gateway


REMOTE = r'''
import json
import os
from pathlib import Path
import shutil
import subprocess
import time

roots = [Path(p) for p in ('/share', '/assets', '/runtime', '/workspace', '/usr/local', '/opt')]
top = {str(root):[p.name for p in sorted(root.iterdir())[:60] if p.is_dir() and p.name not in ('models',)] for root in roots if root.is_dir()}
queue = [(p, 0) for p in roots if p.is_dir()]
deadline = time.monotonic() + 25
repos, binaries, mpi = [], [], []
seen = set()
scanned = 0
while queue and scanned < 20000 and time.monotonic() < deadline:
    current, depth = queue.pop(0)
    scanned += 1
    try:
        real = str(current.resolve())
        if real in seen:
            continue
        seen.add(real)
        if (current / 'src/ep/combine_ht').is_dir() or ((current / '.git').exists() and 'tilexr' in current.name.lower()):
            def git(*args):
                try:
                    result = subprocess.run(['git', '-C', str(current), *args], capture_output=True, text=True, timeout=3)
                    return result.stdout.strip() if result.returncode == 0 else None
                except subprocess.SubprocessError:
                    return None
            repos.append({'path':str(current), 'head':git('rev-parse', 'HEAD'), 'branch':git('branch', '--show-current'), 'has_t4':(current / 'tests/moonep_combine_ht/perf_suite/T4_inter_core_scale/run.py').is_file()})
        children = list(current.iterdir())
        for child in children:
            if child.name == 'tilexr_combine_ht_test' and child.is_file():
                binaries.append(str(child))
            if child.name in ('mpirun', 'mpiexec', 'mpiexec.hydra', 'hydra_pmi_proxy', 'orterun') and child.is_file():
                mpi.append(str(child))
        if depth < 7:
            queue.extend((p, depth + 1) for p in children if p.is_dir() and not p.is_symlink() and p.name not in ('.git', 'models', 'model', 'site-packages', '__pycache__', '.cache', 'node_modules', 'CMakeFiles', 'logs', 'results', '3rdparty', 'third_party'))
    except OSError:
        continue
print(json.dumps({'top':top, 'repos':repos[:15], 'binaries':binaries[:20], 'mpi':mpi[:20], 'scanned':scanned, 'scan_limited':bool(queue)}))
'''


def local_repos():
    queue = [(Path(r'D:\project'), 0)]
    repos = []
    scanned = 0
    while queue and scanned < 3000:
        root, depth = queue.pop(0)
        scanned += 1
        try:
            if (root / 'src/ep/combine_ht').is_dir() or ((root / '.git').exists() and 'tilexr' in root.name.lower()):
                def git(*args):
                    result = subprocess.run(['git', '-C', str(root), *args], capture_output=True, text=True, timeout=5)
                    return result.stdout.strip() if result.returncode == 0 else None
                repos.append({'path':str(root), 'head':git('rev-parse', 'HEAD'), 'branch':git('branch', '--show-current'), 'has_t4':(root / 'tests/moonep_combine_ht/perf_suite/T4_inter_core_scale/run.py').is_file(), 'requested_commit_available':git('cat-file', '-t', 'd8569c6d2795211c192bb86f06045c24c54145c8') == 'commit'})
                continue
            if depth < 4:
                queue.extend((p, depth + 1) for p in root.iterdir() if p.is_dir() and not p.is_symlink() and p.name not in ('.git', 'node_modules', '.venv', 'models', 'site-packages', '3rdparty'))
        except (OSError, subprocess.SubprocessError):
            continue
    return repos


def main():
    with Gateway() as gateway:
        def probe(host):
            command = shlex.join(['docker', 'exec', 'deepep_test', 'python3', '-c', REMOTE])
            try:
                result = gateway.run(host, command, timeout=55)
                if result.returncode:
                    return {'host':host, 'error':'RUNTIME_LOCATION_FAILED'}
                return {'host':host, **json.loads(result.stdout)}
            except (ValueError, OSError, subprocess.SubprocessError):
                return {'host':host, 'error':'RUNTIME_LOCATION_INDETERMINATE'}
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            reports = list(pool.map(probe, ('7.248.102.57', '7.248.102.58')))
    report = {'containers':reports, 'local_repos':local_repos()}
    state = Path.cwd() / 'ep64-t4'
    state.mkdir(exist_ok=True)
    (state / 'runtime-location.json').write_text(json.dumps(report), encoding='utf-8')
    if any('error' in row for row in reports):
        sys.exit(json.dumps(report))
    print(json.dumps(report))


if __name__ == '__main__':
    main()
