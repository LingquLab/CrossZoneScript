"""Prepare/run an isolated ABBA fixture without changing the native kernel."""
import argparse
import datetime
import json
from pathlib import Path
import shlex
import subprocess as sp

from abba_pushonly_common import PIN, PRODUCT_HEAD, SNAPSHOT, SUBDIR, WORK, validate_records
import node_case
from node_pushonly1217 import digest

ROOT = node_case.ROOT
RECIPE = ROOT / SUBDIR
PINS = {'tokenmajor': PIN}
LIBRARY = 'deep_gemm/_C.cpython-312-aarch64-linux-gnu.so'


def verify():
    target = ROOT / SNAPSHOT
    manifest = json.loads((target / 'ep32-build-source.json').read_text())
    expected = json.loads((RECIPE / 'pushonly-expected1217.json').read_text())['tokenmajor']['diagnostic']
    assert manifest['original_revision'] == PIN and manifest['push_only_diagnostic']
    assert all(digest(target / name) == value for name, value in manifest['kernel_sha256'].items())
    assert all(digest(target / name) == value for name, value in expected.items())
    assert digest(target / LIBRARY) == manifest['reused_extension_sha256']
    return manifest


def prepare():
    verify()
    for name, source in [('install', ROOT / 'install'),
            ('TileXR/include/tilexr', ROOT / 'sentinel-tokenmajor1216-ep16-work/TileXR/include/tilexr'),
            ('TileXR/include/deep_gemm', ROOT / SNAPSHOT / 'deep_gemm/include/deep_gemm')]:
        assert source.is_dir()
        link = ROOT / WORK / name
        link.parent.mkdir(parents=True, exist_ok=True)
        if link.is_symlink():
            assert link.resolve() == source.resolve()
        else:
            assert not link.exists()
            link.symlink_to(source.resolve(), target_is_directory=True)
    base = ROOT / 'pushonly1217ram/ep16/recipe'
    old_plan = json.loads((base / 'benchmark-plan.json').read_text())
    generated = {}
    for name in ('run-env.sh', 'run-image-pushonly1217.sh'):
        assert digest(base / name) == old_plan['generated'][name]
        text = (base / name).read_text()
        if name == 'run-env.sh':
            # Preserve the real user HOME; this experiment only changes JIT/TMPDIR.
            lines = text.splitlines(keepends=True)
            text = ''.join(line for line in lines if not line.startswith('export HOME='))
        destination = RECIPE / name
        assert not destination.exists() or destination.read_text() == text
        destination.write_text(text)
        generated[name] = digest(destination)
    for name in ('abba_pushonly_common.py', 'abba_pushonly_bench.py', 'abba_pushonly_run_case.sh'):
        generated[name] = digest(RECIPE / name)
    assert sp.run(['bash', '-n', str(RECIPE / 'abba_pushonly_run_case.sh')], capture_output=True).returncode == 0
    names = (base / 'phase-names-tokenmajor.json').read_text()
    destination = RECIPE / 'phase-names-tokenmajor.json'
    assert not destination.exists() or destination.read_text() == names
    destination.write_text(names)
    plan = dict(revisions=PINS, product_head=PRODUCT_HEAD, native_kernel='UNCHANGED existing token-major push-only',
        source_variants={'tokenmajor': SNAPSHOT}, world_size=16, bs=256, hidden=5120, intermediate=2304,
        experts=384, topk=6, shared=1, backend='mte', routing='balanced', pattern='ABBA', banks=[0,1,0,1],
        performance=dict(warmup_blocks=10, measured_blocks=30, launches_per_block=4, samples_per_layout=60, trace=False),
        profiling=dict(warmup_blocks=2, measured_blocks=1, captures=4, trace=True),
        payload='prepared once; verified by full source checksum before/after',
        receive_initialization='same physical active routed bank fill outside timing on every launch',
        generated=generated, identity=verify()['reused_extension_sha256'])
    path = RECIPE / 'benchmark-plan.json'
    assert not path.exists() or json.loads(path.read_text()) == plan, 'EXISTING_ABBA_PLAN_DIFFERS'
    path.write_text(json.dumps(plan, indent=2))
    return dict(stage='EP16_RECIPE_READY', experiment='ABBA', revisions=PINS, product_head=PRODUCT_HEAD,
                bench_sha256=generated['abba_pushonly_bench.py'], native_kernel='UNCHANGED')


def validate(config):
    output = ROOT / config['case'] / ('node' + str(config['rank']))
    assert (output / 'exit').read_text().strip() == '0'
    for rank in range(8 * config['rank'], 8 * config['rank'] + 8):
        records = json.loads((output / f'rank{rank:02d}.json').read_text())
        identity = json.loads((output / f'rank{rank:02d}-abba-identity.json').read_text())
        validate_records(records, identity, config['phase'])
        assert identity['rank'] == rank and all(row['rank'] == rank for row in records)
        for row in records:
            if row['profiled']:
                info = json.loads((output / row['trace_file']).with_suffix('.json').read_text())
                assert info['complete'] and info['dropped'] == 0 and info['records'] > 0
                assert info['clock_alignment'] == row['alignment']
    return dict(status='PASS', exit_code=0, ranks=8, phase_traces=32 if config['phase'] == 'profile' else 0,
                output_checked=False, payload_checked=True, push_only=True, abba=True)


def run(config, existing=False):
    assert config['phase'] in ('perf', 'profile') and config['variant'] == 'tokenmajor'
    assert config['case'] == 'sentinel-16p-bs256-pushonlyabba1217-tokenmajor-' + config['phase'] + '-mte'
    assert config['rank'] in (0, 1) and len(config['nodes']) == 2
    assert config['nodes'] == sorted(set(config['nodes'])) and all(node in (65,66,67,68) for node in config['nodes'])
    assert config['master'] == '7.248.102.' + str(config['nodes'][0])
    assert (config['port'], config['domain']) == ((63621,2621) if config['phase']=='perf' else (63622,2622))
    plan = json.loads((RECIPE / 'benchmark-plan.json').read_text())
    assert plan['revisions'] == PINS and plan['product_head'] == PRODUCT_HEAD
    assert all(digest(RECIPE / name) == value for name, value in plan['generated'].items())
    verify()
    identity = dict(case=config['case'], node_rank=config['rank'], revision=PIN, variant='tokenmajor',
                    checked_at=datetime.datetime.now(datetime.timezone.utc).isoformat())
    if existing:
        return dict(identity, **validate(config))
    occupancy = node_case.occupancy()
    if set(occupancy.values()) != {'idle'}:
        return dict(identity, status='NOT_IDLE', exit_code=3, occupancy=occupancy)
    available = next(int(line.split()[1]) * 1024 for line in Path('/proc/meminfo').read_text().splitlines()
                     if line.startswith('MemAvailable:'))
    assert available >= 96 * 1024**3
    output = ROOT / config['case'] / ('node' + str(config['rank']))
    log = ROOT / 'logs' / (config['case'] + '-node' + str(config['rank']) + '.log')
    assert not output.exists() and not log.exists(), 'EXISTING_ABBA_CASE_NOT_REPLAYED'
    scratch = '/dev/shm/pushonlyabba1217/' + config['phase']
    env = dict(MEGAMOE_MASTER_ADDR=config['master'], MEGAMOE_JIT_RAM_DIR=scratch+'/jit', TMPDIR=scratch+'/tmp')
    program = 'set -eo pipefail\nsource ' + shlex.quote(str(RECIPE/'run-env.sh')) + '\n'
    program += 'export ' + ' '.join(key+'='+shlex.quote(str(value)) for key,value in env.items()) + '\n'
    program += 'mkdir -p "$MEGAMOE_JIT_RAM_DIR" "$TMPDIR"\n'
    program += "python3 -c 'import shutil; assert shutil.disk_usage(\"/dev/shm\").total >= 32*1024**3'\n"
    program += shlex.join(['bash',str(RECIPE/'abba_pushonly_run_case.sh'),str(ROOT),str(config['rank']),
                          config['case'],str(config['port']),str(config['domain']),config['phase']]) + '\n'
    with log.open('x') as stream:
        execution = sp.run(['timeout','-k','20s','1140s','bash',str(RECIPE/'run-image-pushonly1217.sh'),
                           '/bin/bash','-c',program], stdout=stream, stderr=sp.STDOUT, timeout=1180)
    mounts = sum('/home/cyj/verified32-sentinel/.image-run.' in line for line in Path('/proc/self/mountinfo').read_text().splitlines())
    identity['temporary_mounts'] = mounts
    if execution.returncode:
        text = log.read_text(errors='replace')
        if (output/'run.log').is_file():
            text += '\n' + (output/'run.log').read_text(errors='replace')
        errors = [line[:300] for line in text.splitlines() if any(value in line for value in
                  ('RuntimeError:', 'AssertionError', 'Error:', 'fatal error:'))]
        return dict(identity,status='FAIL',exit_code=execution.returncode,diagnostics=list(dict.fromkeys(errors))[:5])
    assert mounts == 0, 'TEMPORARY_MOUNT_LEAK'
    return dict(identity, **validate(config))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--prepare', action='store_true')
    parser.add_argument('--config-json')
    parser.add_argument('--verify-json')
    args = parser.parse_args()
    try:
        result = prepare() if args.prepare else run(json.loads(args.verify_json or args.config_json),bool(args.verify_json))
        print(json.dumps(result),flush=True)
        raise SystemExit(result.get('exit_code',0))
    except Exception as error:
        import traceback
        frames = [dict(function=frame.name,line=frame.lineno) for frame in traceback.extract_tb(error.__traceback__)[-4:]]
        print(json.dumps(dict(stage='ABBA_NODE_ERROR',error=type(error).__name__,detail=str(error)[:260],frames=frames)),flush=True)
        raise SystemExit(1)
