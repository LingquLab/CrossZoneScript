"""Task-specific preparation, ABBA execution and collection inside the container."""
import base64
import csv
import hashlib
import io
import json
import os
import re
import datetime
from pathlib import Path
import struct
import subprocess
import sys
import tarfile
import zipfile

BASE_PY = '/usr/local/python3.12.13/bin/python'
ROOT = Path('/mnt/share/ep64-flash-region-x/prefix-ab')
ORIGINAL = Path('/mnt/share/ep64-flash-region-x/artifacts-timer/main-timer-fc5a2b9/deep_gemm-0.1.6-cp312-cp312-linux_aarch64.whl')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def setup():
    return '\n'.join([
        'set -e', 'source /usr/local/Ascend/cann/set_env.sh',
        'unset PYTHONHOME PYTHONPATH DG_JIT_CACHE_DIR DJ_JIT_CACHE_DIR',
        'export LD_LIBRARY_PATH=/usr/local/python3.12.13/lib/python3.12/site-packages/torch/lib:/usr/local/python3.12.13/lib/python3.12/site-packages/torch_npu/lib:${LD_LIBRARY_PATH:-}',
        'export HCCL_SOCKET_IFNAME="=enp35s0f2" GLOO_SOCKET_IFNAME=enp35s0f2 ASCEND_RT_VISIBLE_DEVICES=0,1,2,3,4,5,6,7',
        'export DG_JIT_KERNEL_DEBUG_INFO=0 DG_JIT_DEBUG=0 DG_JIT_PRINT_COMPILER_COMMAND=0 DG_PRINT_CONFIGS=0',
    ]) + '\n'


def prepare(options):
    manifest = options['manifest']
    root = ROOT / options['experiment_id']
    root.mkdir(parents=True, exist_ok=False)
    data = ORIGINAL.read_bytes()
    assert sha(data) == manifest['original_wheel_sha256']
    header = options['header'].encode()
    assert sha(header) == manifest['extracted_header_sha256']
    header_name = manifest['header']
    with zipfile.ZipFile(io.BytesIO(data)) as original:
        names = original.namelist()
        contents = {name: original.read(name) for name in names}
        infos = {name: original.getinfo(name) for name in names}
    original_header = contents[header_name]
    assert sha(original_header.replace(b'\r\n', b'\n')) == manifest['original_header_sha256']
    # Preserve the original wheel's line endings: extraction is the only source change.
    if b'\r\n' in original_header:
        assert original_header.count(b'\r\n') == original_header.count(b'\n')
        header = header.replace(b'\n', b'\r\n')
    manifest['header_raw_sha256'] = {'A': sha(original_header), 'B': sha(header)}
    manifest['line_endings'] = 'CRLF' if b'\r\n' in original_header else 'LF'
    modified = dict(contents)
    modified[header_name] = header
    record = next(name for name in names if name.endswith('.dist-info/RECORD'))
    output = io.StringIO(newline='')
    writer = csv.writer(output, lineterminator='\n')
    for name in names:
        payload = modified[name]
        writer.writerow([name, '', ''] if name == record else [name,
            'sha256=' + base64.urlsafe_b64encode(hashlib.sha256(payload).digest()).decode().rstrip('='), len(payload)])
    modified[record] = output.getvalue().encode()
    for arm, files in [('A', contents), ('B', modified)]:
        folder = root / arm
        folder.mkdir()
        wheel = folder / ORIGINAL.name
        with zipfile.ZipFile(wheel, 'w') as archive:
            for name in names:
                archive.writestr(infos[name], files[name])
        manifest[arm] = dict(wheel=str(wheel), wheel_sha256=sha(wheel.read_bytes()),
                            runtime_hashes={n.removeprefix('deep_gemm/'): sha(b)
                                            for n, b in files.items() if n.startswith('deep_gemm/')})
    # Preserve the exact original wheel for A, including its ZIP metadata.
    (root / 'A' / ORIGINAL.name).write_bytes(data)
    manifest['A']['wheel_sha256'] = sha(data)
    assert [n for n in names if contents[n] != modified[n]] == [n for n in names if n in (header_name, record)]
    assert manifest['A']['runtime_hashes'].keys() == manifest['B']['runtime_hashes'].keys()
    assert [n for n in manifest['A']['runtime_hashes']
            if manifest['A']['runtime_hashes'][n] != manifest['B']['runtime_hashes'][n]] == [header_name.removeprefix('deep_gemm/')]
    benchmark = options['benchmark'].encode()
    compile(benchmark, 'benchmark.py', 'exec')
    (root / 'benchmark.py').write_bytes(benchmark)
    manifest['benchmark_sha256'] = sha(benchmark)
    probe = options['probe'].encode()
    compile(probe, 'hccl_probe.py', 'exec')
    (root / 'hccl_probe.py').write_bytes(probe)
    manifest['probe_sha256'] = sha(probe)
    manifest['experiment_id'] = options['experiment_id']
    (root / 'manifest.json').write_text(json.dumps(manifest, indent=2))
    native = next(n for n in manifest['A']['runtime_hashes'] if n.startswith('_C.') and n.endswith('.so'))
    return dict(ok=True, experiment_id=options['experiment_id'], root=str(root),
                changed_runtime_files=[header_name], native_sha256=manifest['A']['runtime_hashes'][native])


def deploy(options):
    root = ROOT / options['experiment_id']
    manifest = json.loads((root / 'manifest.json').read_text())
    fixture = Path('/deepep-test/timer-src/main-timer/tests/test_mega_moe.py')
    assert sha(fixture.read_text().encode()) == manifest['test_source_lf_sha256']
    local = Path('/deepep-test/prefix-ab') / options['experiment_id']
    local.mkdir(parents=True, exist_ok=False)
    for arm in ('A', 'B'):
        venv = local / arm
        log = local / f'install_{arm}.log'
        wheel = Path(manifest[arm]['wheel'])
        assert sha(wheel.read_bytes()) == manifest[arm]['wheel_sha256']
        command = setup() + '\n'.join([
            f'{BASE_PY} -m venv --system-site-packages {venv}',
            f'{venv}/bin/python -m pip install --no-index --no-deps --force-reinstall {wheel}',
        ])
        with log.open('w') as stream:
            p = subprocess.run(['bash', '-lc', command], stdout=stream, stderr=subprocess.STDOUT, timeout=180)
        assert p.returncode == 0, str(log)
    return audit(options)


def audit(options):
    root = ROOT / options['experiment_id']
    manifest = json.loads((root / 'manifest.json').read_text())
    counts = {}
    for arm in ('A', 'B'):
        package = Path('/deepep-test/prefix-ab') / options['experiment_id'] / arm / 'lib/python3.12/site-packages/deep_gemm'
        for name, expected in manifest[arm]['runtime_hashes'].items():
            assert sha((package / name).read_bytes()) == expected, arm + ':' + name
        counts[arm] = len(manifest[arm]['runtime_hashes'])
    assert sha((root / 'benchmark.py').read_bytes()) == manifest['benchmark_sha256']
    return dict(ok=True, verified_files=counts)


def preflight(options):
    experiment, node = options['experiment_id'], options['node_rank']
    root = ROOT / experiment
    local = Path('/deepep-test/prefix-ab') / experiment
    log = local / 'hccl-preflight.log'
    assert not log.exists(), 'Inspect an existing probe instead of replaying'
    command = setup() + '\n'.join([
        f'export MASTER_ADDR=141.61.54.180 MASTER_PORT=30022 WORLD_SIZE=8 RANK={node}',
        f'exec timeout --signal=TERM --kill-after=15s 180 {local}/A/bin/python -u {root}/hccl_probe.py',
    ])
    with log.open('w') as stream:
        p = subprocess.run(['bash', '-lc', command], stdout=stream, stderr=subprocess.STDOUT, timeout=210)
    return dict(ok=p.returncode == 0 and 'EP64_HCCL_MIN_OK' in log.read_text(errors='replace'),
                exit_code=p.returncode, log=str(log))



def preflight_diagnose(options):
    log = Path('/deepep-test/prefix-ab') / options['experiment_id'] / 'hccl-preflight.log'
    assert log.is_file()
    lines = log.read_text(errors='replace').splitlines()
    selected = [line[:500] for line in lines if any(word in line for word in
        ('Error', 'error', 'Traceback', 'File ', 'AssertionError', 'EP64_HCCL_MIN_OK'))]
    return dict(ok=True, log=str(log), bytes=log.stat().st_size, diagnostics=selected[-16:])



def runtime_diagnose(options):
    probe = Path('/deepep-test/prefix-ab') / options['experiment_id'] / 'hccl-preflight.log'
    text = probe.read_text(errors='replace')
    pids = set(re.findall(r'PID[:= ]+(\d+)', text))
    start = datetime.datetime(2026, 12, 4, 11, 58, tzinfo=datetime.timezone.utc).timestamp()
    end = start + 180
    roots = [Path('/root/ascend/log'), Path('/var/log/npu'), Path('/var/log/ascend')]
    topology, candidates = [], []
    for root in roots:
        if not root.is_dir():
            continue
        topology.append(dict(root=str(root), children=sorted(p.name for p in root.iterdir())[:20]))
        count = 0
        for directory, dirs, names in os.walk(root):
            dirs.sort()
            count += 1
            if count > 300:
                break
            for name in sorted(names):
                path = Path(directory) / name
                if path.is_file() and any(pid in name for pid in pids) and start <= path.stat().st_mtime <= end:
                    candidates.append(path)
    evidence = []
    for path in sorted(candidates)[:12]:
        with path.open('rb') as stream:
            stream.seek(max(0, path.stat().st_size - 524288))
            lines = stream.read().decode(errors='replace').splitlines()
        matches = [line[:700] for line in lines if ('11:58:' in line or '11:59:' in line)
                   and any(word in line.lower() for word in ('error', 'failed', '0x2a', 'exception'))]
        evidence.append(dict(path=str(path), bytes=path.stat().st_size, first_errors=matches[:12]))
    return dict(ok=True, read_only=True, pid_count=len(pids), topology=topology,
                matching_files=len(candidates), evidence=evidence)



def device_diagnose(options):
    start = datetime.datetime(2026, 12, 4, 11, 58, tzinfo=datetime.timezone.utc).timestamp()
    end = start + 180
    roots = [Path('/root/ascend/log'), Path('/var/log/npu/slog'), Path('/var/log/ascend')]
    evidence, directories = [], []
    for root in roots:
        count = 0
        for directory, dirs, names in os.walk(root):
            dirs.sort()
            count += 1
            if count > 250:
                break
            if 'plog' in directory:
                dirs[:] = []
                continue
            if len(directories) < 24:
                directories.append(directory)
            for name in sorted(names):
                path = Path(directory) / name
                if len(evidence) >= 4 or not path.is_file() or not start <= path.stat().st_mtime <= end:
                    continue
                if not any(word in str(path).lower() for word in ('aicpu', 'device', 'slog', 'hccl')):
                    continue
                with path.open('rb') as stream:
                    stream.seek(max(0, path.stat().st_size-1048576))
                    lines = stream.read().decode(errors='replace').splitlines()
                matches = [line[:500] for line in lines if ('11:58:' in line or '11:59:' in line)
                           and any(word in line.lower() for word in ('error', 'failed', 'exception', 'pthread', 'threadinit'))]
                if matches:
                    evidence.append(dict(path=str(path), first_errors=matches[:6]))
    health = []
    for device in range(8):
        p = subprocess.run(['npu-smi', 'info', '-t', 'health', '-i', str(device)],
                           capture_output=True, text=True, timeout=10)
        health.append(dict(device=device, exit_code=p.returncode,
                           status=[line.strip()[:200] for line in p.stdout.splitlines()
                                   if any(w in line.lower() for w in ('health', 'alarm', 'fault', 'error'))][:6]))
    return dict(ok=True, read_only=True, directories=directories, health=health, evidence=evidence)


def run(options):
    audit(options)
    experiment, block, arm, node = [options[k] for k in ('experiment_id', 'block', 'arm', 'node_rank')]
    parent = Path('/deepep-test/prefix-ab-runs') / experiment / f'block_{block}_{arm}' / f'node_{node}'
    parent.mkdir(parents=True, exist_ok=False)
    root = ROOT / experiment
    python = Path('/deepep-test/prefix-ab') / experiment / arm / 'bin/python'
    cache = Path('/deepep-test/prefix-ab') / experiment / 'jit' / arm
    command = setup() + '\n'.join([
        f'export MASTER_ADDR=141.61.54.180 MASTER_PORT={30012 + block} WORLD_SIZE=8 RANK={node}',
        f'export DG_JIT_CACHE_DIR={cache}',
        f'exec timeout --signal=TERM --kill-after=20s 1200 {python} -u {root}/benchmark.py '
        f'--arm {arm} --block {block} --output-dir {parent}/results',
    ])
    with (parent / 'test.log').open('w') as log:
        p = subprocess.run(['bash', '-lc', command], stdout=log, stderr=subprocess.STDOUT, timeout=1250)
    result = dict(ok=p.returncode == 0, exit_code=p.returncode, arm=arm, block=block,
                  summaries=len(list((parent / 'results').glob('rank*_summary.json'))), directory=str(parent))
    (parent / 'exit-code.txt').write_text(str(p.returncode))
    (parent / 'run-result.json').write_text(json.dumps(result))
    return result


def elf_sections(data):
    if data[:6] != b'\x7fELF\x02\x01':
        return {}
    offset = struct.unpack_from('<Q', data, 40)[0]
    size, count, strings_index = struct.unpack_from('<HHH', data, 58)
    if not count or strings_index >= count:
        return {}
    sections = [struct.unpack_from('<IIQQQQIIQQ', data, offset + i * size) for i in range(count)]
    strings = sections[strings_index]
    names = data[strings[4]:strings[4] + strings[5]]
    result = {}
    for entry in sections:
        if entry[2] & 4 and entry[5]:
            name = names[entry[0]:].split(b'\0')[0].decode(errors='replace')
            result[name] = dict(bytes=entry[5], sha256=sha(data[entry[4]:entry[4] + entry[5]]))
    return result


def collect(options):
    experiment, node = options['experiment_id'], options['node_rank']
    root = ROOT / experiment
    manifest = json.loads((root / 'manifest.json').read_text())
    local = Path('/deepep-test/prefix-ab-runs') / experiment
    blocks = []
    for block, arm in enumerate(manifest['order']):
        parent = local / f'block_{block}_{arm}' / f'node_{node}'
        assert (parent / 'exit-code.txt').read_text().strip() == '0'
        rows = [json.loads(p.read_text()) for p in sorted((parent / 'results').glob('rank*_summary.json'))]
        assert len(rows) == 8 and {r['rank'] for r in rows} == set(range(node * 8, node * 8 + 8))
        assert all(r['world'] == 64 and r['arm'] == arm and r['block'] == block and r['expert_counts_valid'] for r in rows)
        jsons = list((parent / 'results/trace').glob('rank*_timer.json'))
        assert len(jsons) == 8
        for path in jsons:
            trace = json.loads(path.read_text())
            assert trace['metadata']['timer_protocol'] == 3
            events = [e for e in trace['traceEvents'] if e.get('ph') == 'X']
            assert sum(e['name'] == 'AIV_METADATA' for e in events) == 32
            with path.with_suffix('.csv').open(newline='') as stream:
                assert sum(1 for _ in csv.DictReader(stream)) == len(events)
        blocks.append(dict(block=block, arm=arm, ranks=rows))
    binaries = {}
    for arm in ('A', 'B'):
        entries = []
        cache = Path('/deepep-test/prefix-ab') / experiment / 'jit' / arm
        for source in cache.rglob('kernel.asc'):
            code = source.read_text()
            if 'mega_moe_impl<' not in code:
                continue
            binary = source.with_name('kernel.o')
            meta = json.loads(source.with_name('meta.json').read_text())
            entries.append(dict(source_sha256=sha(source.read_bytes()), binary_sha256=sha(binary.read_bytes()),
                                binary_bytes=binary.stat().st_size, executable_sections=elf_sections(binary.read_bytes()),
                                compiler_options=meta['compiler_options']))
        assert len(entries) == 2, 'Expected timer-off and timer-on MegaMoE binaries'
        binaries[arm] = entries
    archive = root / f'node_{node}.tgz'
    assert not archive.exists()
    partial = archive.with_suffix('.tgz.partial')
    with tarfile.open(partial, 'w:gz') as output:
        for block, arm in enumerate(manifest['order']):
            output.add(local / f'block_{block}_{arm}' / f'node_{node}', arcname=f'block_{block}_{arm}/node_{node}')
    partial.rename(archive)
    return dict(ok=True, blocks=blocks, binaries=binaries,
                archive=dict(path=str(archive), bytes=archive.stat().st_size, sha256=sha(archive.read_bytes())))


def diagnose(options):
    experiment, node = options['experiment_id'], options['node_rank']
    result = []
    for block, arm in enumerate(['A', 'B', 'B', 'A']):
        parent = Path('/deepep-test/prefix-ab-runs') / experiment / f'block_{block}_{arm}' / f'node_{node}'
        log = parent / 'test.log'
        if log.exists():
            messages = [line[:400] for line in log.read_text(errors='replace').splitlines()
                        if any(word in line for word in ('Error', 'error:', 'Traceback', 'FAILED'))]
            result.append(dict(block=block, arm=arm, diagnostics=messages[-10:],
                               exit_code=(parent/'exit-code.txt').read_text() if (parent/'exit-code.txt').exists() else None))
    return dict(ok=True, results=result)


if __name__ == '__main__':
    action = sys.argv[1]
    options = json.load(sys.stdin)
    try:
        print(json.dumps(globals()[action](options)))
    except Exception as error:
        print(json.dumps(dict(ok=False, reason=type(error).__name__, detail=str(error)[:300])))
        sys.exit(1)
