"""Bounded task-specific validation and EP64 execution inside the existing container."""
import csv
import hashlib
import importlib.util
import json
import io
from pathlib import Path
import re
import statistics
import subprocess
import sys
import tarfile

SHARE = Path('/mnt/share/ep64-flash-region-x')


def audit(sha):
    artifact = SHARE / 'artifacts-internal-allgather' / sha
    manifest = json.loads((artifact / 'manifest.json').read_text())
    wheel = artifact / manifest['wheel']
    assert hashlib.sha256(wheel.read_bytes()).hexdigest() == manifest['wheel_sha256']
    spec = importlib.util.find_spec('deep_gemm')
    assert spec and spec.origin
    package = Path(spec.origin).resolve().parent
    assert str(package).startswith('/deepep-test/internal-allgather-env/' + sha + '/')
    for name, expected in manifest['runtime_hashes'].items():
        assert hashlib.sha256((package / name).read_bytes()).hexdigest() == expected, name
    return dict(ok=True, candidate_commit=sha, verified_files=len(manifest['runtime_hashes']))



def deploy(options):
    sha = options['candidate_commit']
    artifact = SHARE / 'artifacts-internal-allgather' / sha
    manifest = json.loads((artifact/'manifest.json').read_text())
    assert json.loads((artifact/'build-result.json').read_text())['ok']
    wheel = artifact/manifest['wheel']
    assert hashlib.sha256(wheel.read_bytes()).hexdigest() == manifest['wheel_sha256']
    data = (artifact/'candidate-src.tgz').read_bytes()
    assert hashlib.sha256(data).hexdigest() == manifest['archive_sha256']
    source = Path('/deepep-test/internal-allgather-src') / sha
    source.mkdir(parents=True, exist_ok=False)
    with tarfile.open(fileobj=io.BytesIO(data)) as package:
        package.extractall(source, filter='data')
    python = Path('/deepep-test/internal-allgather-env') / sha / 'bin/python'
    shell = '\n'.join(['set -e', 'source /usr/local/Ascend/cann/set_env.sh',
        'unset PYTHONHOME PYTHONPATH DG_JIT_CACHE_DIR DJ_JIT_CACHE_DIR',
        f'/usr/local/python3.12.13/bin/python -m venv --system-site-packages {python.parent.parent}',
        f'{python} -m pip install --no-index --no-deps --force-reinstall {wheel}'])
    with (source/'install.log').open('w') as log:
        p = subprocess.run(['bash','-lc',shell], stdout=log,stderr=subprocess.STDOUT,timeout=180)
    assert p.returncode == 0
    (source/'hccl_probe.py').write_text(options['probe'])
    return dict(ok=True,candidate_commit=sha,python=str(python),source=str(source))


def preflight(options):
    sha, node = options['candidate_commit'], options['node_rank']
    source = Path('/deepep-test/internal-allgather-src') / sha
    python = Path('/deepep-test/internal-allgather-env') / sha / 'bin/python'
    log = source / ('hccl-'+options['run_id']+'.log')
    assert not log.exists()
    shell = '\n'.join(['set -e', 'source /usr/local/Ascend/cann/set_env.sh',
        'unset PYTHONHOME PYTHONPATH DG_JIT_CACHE_DIR DJ_JIT_CACHE_DIR',
        'export LD_LIBRARY_PATH=/usr/local/python3.12.13/lib/python3.12/site-packages/torch/lib:/usr/local/python3.12.13/lib/python3.12/site-packages/torch_npu/lib:${LD_LIBRARY_PATH:-}',
        f'export MASTER_ADDR=141.61.54.180 MASTER_PORT=30122 WORLD_SIZE=8 RANK={node}',
        'export HCCL_SOCKET_IFNAME="=enp35s0f2" GLOO_SOCKET_IFNAME=enp35s0f2 ASCEND_RT_VISIBLE_DEVICES=0,1,2,3,4,5,6,7',
        f'exec timeout --signal=TERM --kill-after=15s 180 {python} -I -u {source}/hccl_probe.py'])
    with log.open('w') as stream:
        p = subprocess.run(['bash','-lc',shell],stdout=stream,stderr=subprocess.STDOUT,timeout=210)
    return dict(ok=p.returncode==0 and 'EP64_HCCL_MIN_OK' in log.read_text(errors='replace'),exit_code=p.returncode,log=str(log))


def run(options):
    sha, node, run_id = options['candidate_commit'], options['node_rank'], options['run_id']
    source = Path('/deepep-test/internal-allgather-src') / sha
    python = Path('/deepep-test/internal-allgather-env') / sha / 'bin/python'
    parent = Path('/deepep-test/internal-allgather-runs') / run_id / f'node_{node}'
    parent.mkdir(parents=True, exist_ok=False)
    (parent / 'run-config.json').write_text(json.dumps(options, indent=2))
    command = ' '.join([
        str(python), '-u', 'tests/test_mega_moe_internal_allgather.py',
        '--num-processes 8 --num-tokens 1024 --hidden 5120 --intermediate-hidden 2304',
        '--num-experts 384 --num-topk 6 --num-shared-experts 1 --routing balanced',
        '--warmup 5 --iterations 20 --trace --output-dir', str(parent / 'results'),
    ])
    shell = '\n'.join([
        'set -e', 'source /usr/local/Ascend/cann/set_env.sh',
        'unset PYTHONHOME PYTHONPATH DG_JIT_CACHE_DIR DJ_JIT_CACHE_DIR',
        'export LD_LIBRARY_PATH=/usr/local/python3.12.13/lib/python3.12/site-packages/torch/lib:/usr/local/python3.12.13/lib/python3.12/site-packages/torch_npu/lib:${LD_LIBRARY_PATH:-}',
        'export MASTER_ADDR=141.61.54.180 MASTER_PORT=30112 WORLD_SIZE=8 RANK=' + str(node),
        'export HCCL_SOCKET_IFNAME="=enp35s0f2" GLOO_SOCKET_IFNAME=enp35s0f2 ASCEND_RT_VISIBLE_DEVICES=0,1,2,3,4,5,6,7',
        'export DG_JIT_CACHE_DIR=' + str(parent / 'jit'),
        'cd ' + str(source),
        'exec timeout --signal=TERM --kill-after=20s 1200 ' + command,
    ])
    with (parent / 'test.log').open('w') as log:
        p = subprocess.run(['bash', '-lc', shell], stdout=log, stderr=subprocess.STDOUT, timeout=1250)
    (parent / 'exit-code.txt').write_text(str(p.returncode))
    result = dict(ok=p.returncode == 0, test_exit_code=p.returncode, run_directory=str(parent),
                  summary_count=len(list((parent / 'results').glob('rank*_allgather_summary.json'))))
    (parent / 'run-result.json').write_text(json.dumps(result))
    return result


def collect(options):
    node = options['node_rank']
    parent = Path('/deepep-test/internal-allgather-runs') / options['run_id'] / f'node_{node}'
    assert (parent / 'exit-code.txt').read_text().strip() == '0'
    files = sorted((parent / 'results').glob('rank*_allgather_summary.json'))
    assert len(files) == 8
    rows = [json.loads(p.read_text()) for p in files]
    assert {r['rank'] for r in rows} == set(range(node * 8, node * 8 + 8))
    assert all(r['world'] == 64 and len(r['validation']) == 3 for r in rows)
    traces = {}
    for mode in ('baseline', 'allgather'):
        values = []
        jsons = sorted((parent / 'results' / mode).glob('rank*_timer.json'))
        assert len(jsons) == 8
        for file in jsons:
            data = json.loads(file.read_text())
            assert data['metadata']['timer_protocol'] == 3
            events = [e for e in data['traceEvents'] if e.get('ph') == 'X']
            metadata = [e for e in events if e['name'] == 'AIV_METADATA']
            assert len(metadata) == 32
            values.extend(e['dur'] for e in metadata)
            with file.with_suffix('.csv').open(newline='') as stream:
                assert sum(1 for _ in csv.DictReader(stream)) == len(events)
        traces[mode] = values
    result = dict(ok=True, node_rank=node, ranks=rows, metadata_us=traces)
    (parent / 'validation.json').write_text(json.dumps(result))
    shared = SHARE / 'internal-allgather-runs' / options['run_id']
    shared.mkdir(parents=True, exist_ok=True)
    archive = shared / f'node_{node}.tgz'
    assert not archive.exists()
    partial = archive.with_suffix('.tgz.partial')
    with tarfile.open(partial, 'w:gz') as tar:
        for name in ('results', 'run-config.json', 'test.log', 'exit-code.txt', 'run-result.json', 'validation.json'):
            tar.add(parent / name, arcname=f'node_{node}/' + name)
    partial.rename(archive)
    result['archive'] = dict(path=str(archive), bytes=archive.stat().st_size,
                             sha256=hashlib.sha256(archive.read_bytes()).hexdigest())
    return result


def diagnose(options):
    parent = Path('/deepep-test/internal-allgather-runs') / options['run_id'] / f"node_{options['node_rank']}"
    log = parent / 'test.log'
    if not log.is_file():
        log = (Path('/deepep-test/internal-allgather-src') / options['candidate_commit'] /
               ('hccl-'+options['run_id']+'.log'))
    result = dict(node_rank=options['node_rank'], log_exists=log.is_file())
    if log.is_file():
        text = log.read_text(errors='replace')
        # Return diagnostic messages, not source code listings or entire compiler logs.
        matches = [line[:400] for line in text.splitlines()
                   if re.search(r'error:|Error:|AssertionError|NotImplementedError|FAILED|Traceback', line)]
        result['diagnostics'] = matches[-12:]
        result['log_bytes'] = log.stat().st_size
    exit_file = parent / 'exit-code.txt'
    result['exit_code'] = exit_file.read_text().strip() if exit_file.exists() else None
    return result


if __name__ == '__main__':
    action, options = sys.argv[1], json.loads(sys.argv[2])
    try:
        if action == 'deploy':
            result = deploy(options)
        elif action == 'preflight':
            result = preflight(options)
        elif action == 'audit':
            result = audit(options['candidate_commit'])
        elif action == 'run':
            result = run(options)
        elif action == 'collect':
            result = collect(options)
        elif action == 'diagnose':
            result = diagnose(options)
        else:
            raise ValueError(action)
        print(json.dumps(result))
    except Exception as error:
        print(json.dumps(dict(ok=False, reason=type(error).__name__, detail=str(error)[:300])))
        sys.exit(1)
