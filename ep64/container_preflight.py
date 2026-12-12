import concurrent.futures
import json
from pathlib import Path
import shlex
import subprocess
import sys

from preflight import Gateway, HOSTS


CONTAINER_PROBE = r'''
import json
import os
from pathlib import Path
import shutil
import subprocess
import time

def command(argv):
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=4)
        return result.stdout.strip() if result.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None

tools = {name:shutil.which(name) for name in ('python3', 'mpirun', 'mpiexec', 'cmake', 'git', 'ssh', 'msprof', 'npu-smi', 'ccec')}
mpi = []
for base in ('/usr/bin', '/usr/local/bin', '/opt/ompi/bin', '/home/anaconda3/bin', '/root/miniconda3/bin', '/opt/conda/bin'):
    executable = Path(base) / 'mpirun'
    if executable.is_file():
        version = command([str(executable), '--version'])
        mpi.append({'path':str(executable), 'version':version.splitlines()[:2] if version else []})
repos = []
binaries = []
queue = [(Path(p), 0) for p in ('/root', '/workspace', '/data', '/home', '/opt', '/app', '/code', '/tmp')]
deadline = time.monotonic() + 15
visited = 0
while queue and visited < 5000 and time.monotonic() < deadline:
    current, depth = queue.pop(0)
    visited += 1
    try:
        t4 = current / 'tests/moonep_combine_ht/perf_suite/T4_inter_core_scale/run.py'
        if t4.is_file():
            def git(*args):
                return command(['git', '-C', str(current), *args])
            status = git('status', '--porcelain', '--untracked-files=no')
            repos.append({'path':str(current), 'head':git('rev-parse', 'HEAD'), 'branch':git('branch', '--show-current'),
                          'tracked_changes':len(status.splitlines()) if status else 0,
                          'requested_commit_available':git('cat-file', '-t', 'd8569c6d2795211c192bb86f06045c24c54145c8') == 'commit'})
            for directory, dirs, files in os.walk(current):
                relative = Path(directory).relative_to(current)
                if len(relative.parts) >= 6:
                    dirs.clear()
                dirs[:] = [d for d in dirs if d not in ('.git', 'CMakeFiles', '3rdparty', 'node_modules', '.venv')]
                if 'tilexr_combine_ht_test' in files:
                    path = Path(directory) / 'tilexr_combine_ht_test'
                    binaries.append({'path':str(path), 'executable':os.access(path, os.X_OK)})
                if time.monotonic() >= deadline:
                    break
            continue
        if depth < 5:
            children = list(current.iterdir())
            queue.extend((child, depth + 1) for child in children[:200] if child.is_dir() and not child.is_symlink() and child.name not in ('.git', '.cache', 'proc', 'sys', 'venv', 'node_modules', 'site-packages', 'anaconda3', 'miniconda3', 'CMakeFiles'))
    except (OSError, subprocess.SubprocessError):
        continue
print(json.dumps({'uid':os.getuid(), 'cwd':os.getcwd(), 'tools':tools, 'mpi':mpi, 'repos':repos[:10], 'binaries':binaries[:20],
                  'cann':[str(p) for p in Path('/usr/local/Ascend').glob('*/set_env.sh')][:10], 'scanned':visited}))
'''


HOST_PROBE = r'''
import json
import subprocess
import sys

probe = json.loads(sys.argv[1])
inspection = subprocess.run(['docker', 'inspect', '--format', '{{json .HostConfig.NetworkMode}}|{{json .Config.WorkingDir}}|{{json .Mounts}}', 'deepep_test'], capture_output=True, text=True, timeout=5)
assert inspection.returncode == 0, 'CONTAINER_INSPECTION_FAILED'
network, workdir, mounts = inspection.stdout.strip().split('|', 2)
result = subprocess.run(['docker', 'exec', 'deepep_test', 'python3', '-c', probe], capture_output=True, text=True, timeout=35)
if result.returncode:
    sys.exit('CONTAINER_PROBE_FAILED')
report = json.loads(result.stdout)
report['network'] = json.loads(network)
report['workdir'] = json.loads(workdir)
report['mounts'] = [{'source':m['Source'], 'destination':m['Destination']} for m in json.loads(mounts)][:20]
print(json.dumps(report))
'''


def main():
    with Gateway() as gateway:
        def probe(host):
            try:
                command = shlex.join(['python3', '-c', HOST_PROBE, json.dumps(CONTAINER_PROBE)])
                result = gateway.run(host, command, timeout=60)
                if result.returncode:
                    return {'host':host, 'error':'CONTAINER_PROBE_FAILED'}
                return {'host':host, **json.loads(result.stdout)}
            except (ValueError, OSError, subprocess.SubprocessError):
                return {'host':host, 'error':'CONTAINER_PROBE_INDETERMINATE'}
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            reports = list(pool.map(probe, HOSTS))
    state = Path.cwd() / 'ep64-t4'
    state.mkdir(exist_ok=True)
    (state / 'container-preflight.json').write_text(json.dumps(reports), encoding='utf-8')
    if any('error' in report for report in reports):
        sys.exit(json.dumps(reports))
    print(json.dumps(reports))


if __name__ == '__main__':
    main()
