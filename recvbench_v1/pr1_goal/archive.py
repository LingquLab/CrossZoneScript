"""Preserve raw EP64 traces in Green, verify every file, then analyze existing data."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tarfile
from analyze_profile import analyze
from control_common import ROOT, HOSTS


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert set(args) == {'variant'} and args['variant'] in ('baseline', 'candidate')
    variant = args['variant']
    state = Path.cwd() / 'rbp-goal-control'
    launched = json.loads((state / (variant + '-result.json')).read_text(encoding='utf-8'))
    assert launched['status'] == 'PASS' and launched['all_64_idle_at_launch']
    destination = Path.home() / 'Desktop/URMA技术报告/megamoe/recv_block_bench_20261217_5acbd76/ep64-balanced' / (variant + '-pr1-goal-a' + str(launched['attempt']).zfill(3))
    display_destination = destination
    if os.name == 'nt':
        destination = Path('\\\\?\\' + str(destination.absolute()))
    destination.mkdir(parents=True, exist_ok=True)
    native = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'System32/OpenSSH/ssh.exe'
    ssh = str(native) if native.is_file() else shutil.which('ssh')
    assert ssh
    pack = r'''
import hashlib,json,sys,tarfile
from pathlib import Path
r=Path(ROOT_PATH);run=r/RUN_NAME;node=NODE
receipt=json.loads((run/'node-result.json').read_text());assert receipt['status']=='PASS' and receipt['exit']==0
owned=[]
for p in Path('/proc').iterdir():
 if not p.name.isdigit():continue
 try:a=(p/'cmdline').read_bytes().split(bytes([0]))
 except OSError:continue
 if any(x.decode(errors='replace') in (str(r/'recvbench-pr1g-worker.py'),str(r/'recvbench-pr1g-node.py')) for x in a):owned.append(int(p.name))
assert not owned,('Owned worker still active',owned)
files=[]
for p in sorted(run.rglob('*')):
 if not p.is_file():continue
 assert not p.is_symlink()
 rel=p.relative_to(run)
 name=rel.as_posix() if rel.parts[0].startswith('rank') else 'nodes/node'+str(node)+'/'+rel.as_posix()
 files.append((p,name))
assert sum(name.endswith('_timer.json') and '/timer-trace-' in name for p,name in files)==24
manifest=[{'path':name,'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p,name in files]
m=r/'build'/('raw-balanced-'+VARIANT+'-node'+str(node)+'-manifest.json');raw=json.dumps(manifest,indent=2).encode()
if m.exists():assert m.read_bytes()==raw
else:m.write_bytes(raw)
archive=r/'build'/('raw-balanced-'+VARIANT+'-node'+str(node)+'.tar.gz')
if not archive.exists():
 with tarfile.open(archive,'w:gz') as t:
  for p,name in files:t.add(p,arcname=name,recursive=False)
  t.add(m,arcname='nodes/node'+str(node)+'/archive-manifest.json',recursive=False)
sys.stdout.buffer.write(archive.read_bytes())
'''.replace('ROOT_PATH', repr(ROOT)).replace('VARIANT', repr(variant)).replace('RUN_NAME',repr(launched['run_name']))

    def download(node):
        cached = destination / 'archives' / ('node' + str(node) + '.tar.gz')
        if cached.is_file():
            return node, cached.read_bytes()
        code = pack.replace('NODE', str(node))
        command = shlex.join(['runc', '--root', '/run/pr3-portable-state', 'exec', 'deepep-tilexr-pr3',
            '/opt/pr3/venv/bin/python3', '-c', code])
        p = subprocess.run([ssh, '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', HOSTS[node], command],
            capture_output=True, timeout=240)
        (state / (variant + '-archive-node' + str(node) + '.stderr')).write_bytes(p.stderr)
        if p.returncode:
            raise RuntimeError(json.dumps(dict(phase='archive', node=node, ssh_exit=p.returncode,
                error_tail=[x[:500] for x in p.stderr.decode(errors='replace').splitlines()
                    if x.strip() and not x.startswith('Authorized users only.')][-4:])))
        return node, p.stdout

    # Extract each two-host batch before requesting the next, bounding retained binary output.
    archives = []
    for first in range(0, 8, 2):
        with ThreadPoolExecutor(max_workers=2) as pool:
            downloads = list(pool.map(download, range(first, first + 2)))
        for node, payload in downloads:
            archive_path = destination / 'archives' / ('node' + str(node) + '.tar.gz')
            archive_path.parent.mkdir(exist_ok=True)
            if archive_path.exists():
                assert archive_path.read_bytes() == payload, 'Prior archive differs; preserve both evidence sets'
            else:
                archive_path.write_bytes(payload)
            with tarfile.open(fileobj=io.BytesIO(payload), mode='r:gz') as archive:
                members = archive.getmembers()
                assert all(m.isfile() and not Path(m.name).is_absolute() and '..' not in Path(m.name).parts for m in members)
                for member in members:
                    path = destination / member.name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    raw = archive.extractfile(member).read()
                    if path.exists():
                        assert path.read_bytes() == raw, ('Existing evidence differs', member.name)
                    else:
                        path.write_bytes(raw)
            manifest_path = destination / 'nodes' / ('node' + str(node)) / 'archive-manifest.json'
            manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
            for row in manifest:
                path = destination / row['path']
                assert path.stat().st_size == row['bytes'] and hashlib.sha256(path.read_bytes()).hexdigest() == row['sha256']
            archives.append(dict(node=node, bytes=len(payload), sha256=hashlib.sha256(payload).hexdigest(),
                files_verified=len(manifest)))
        del downloads
    traces = list(destination.glob('rank*/timer-trace-*/*_timer.json'))
    assert len(traces) == 192
    archive_result = dict(status='PASS', destination=str(display_destination), variant=variant, ranks=64,
        trace_json_files=len(traces), trace_json_bytes=sum(p.stat().st_size for p in traces),
        all_sha256_verified=True, archives=archives,resource_locks_used=False,goal_deadline_utc='2026-12-17T19:01:49Z', all_task_workers_exited=True, npu_workload_replayed=False)
    (destination / 'preservation.json').write_text(json.dumps(archive_result, indent=2), encoding='utf-8')
    try:
        result = analyze(destination, variant)
    except Exception as exc:
        raise RuntimeError(json.dumps(dict(download_status='PASS', trace_json_files=192,
            analysis_error=type(exc).__name__, detail=str(exc)[:1200]))) from exc
    (destination / 'performance-analysis.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    report = dict(status='PASS', archive=archive_result,
        kernel_details=[{k:v for k,v in item.items() if k not in ('per_rank','per_iteration')} for item in result['kernel_details']],
        receive_block_statistics={k:v for k,v in result['receive_block_statistics'].items() if k != 'per_rank'},
        timer_in_performance=True, retained_per_rank=25, validation_scope=result['validation_scope'], npu_workload_replayed=False)
    (state / (variant + '-analysis-result.json')).write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=True))


if __name__ == '__main__':
    main()
