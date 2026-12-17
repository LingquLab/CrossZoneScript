"""Prepare isolated header-only push diagnostics and run one EP16 node case."""
import argparse
import datetime
import json
from pathlib import Path
import shlex
import shutil
import subprocess as sp

import make_bench
import node_case
import pushonly_patch1217 as patch

ROOT = node_case.ROOT
RECIPE = ROOT / 'pushonly1217ram/ep16/recipe'
PINS, TARGETS = patch.PINS, patch.TARGETS
LIBRARY = 'deep_gemm/_C.cpython-312-aarch64-linux-gnu.so'


def digest(path):
    return patch.sha(path.read_bytes())


def verify(variant):
    target = ROOT / TARGETS[variant]
    manifest = json.loads((target / 'ep32-build-source.json').read_text())
    expected = json.loads((RECIPE / 'pushonly-expected1217.json').read_text())[variant]
    assert manifest['original_revision'] == PINS[variant] and manifest['push_only_diagnostic']
    assert all(digest(target / name) == value for name, value in manifest['kernel_sha256'].items())
    assert all(digest(target / name) == value for name, value in expected['diagnostic'].items())
    assert digest(target / LIBRARY) == manifest['reused_extension_sha256']
    return manifest


def prepare():
    expected = json.loads((RECIPE / 'pushonly-expected1217.json').read_text())
    identities = {}
    for variant, pin in PINS.items():
        original = ROOT / patch.SOURCES[variant]
        saved = json.loads((original / 'ep32-build-source.json').read_text())
        assert saved['original_revision'] == pin, 'SOURCE_REVISION_IDENTITY'
        assert all(digest(original / name) == value for name, value in saved['kernel_sha256'].items()), 'SOURCE_MANIFEST_IDENTITY'
        formats = {}
        for name, value in expected[variant]['original'].items():
            data = (original / name).read_bytes()
            normalized = data.replace(b'\r\n', b'\n')
            formats[name] = dict(raw_sha256=patch.sha(data), lf_normalized_sha256=patch.sha(normalized),
                                 bytes=len(data), crlf=data.count(b'\r\n'), lf=data.count(b'\n'))
            assert patch.sha(normalized) == value, 'SOURCE_TEXT_IDENTITY_' + variant + '_' + Path(name).name
        target = ROOT / TARGETS[variant]
        if target.exists():
            verify(variant)
        else:
            shutil.copytree(original, target, ignore=shutil.ignore_patterns('.git', '__pycache__', '*.pyc', 'build', 'jit'))
            mega, phase = patch.patch_kernel((target / patch.MEGA).read_text(), (target / patch.PHASE).read_text())
            (target / patch.MEGA).write_text(mega)
            (target / patch.PHASE).write_text(phase)
            kernels = {str(path.relative_to(target)): digest(path)
                       for path in (target / 'deep_gemm/include').rglob('*') if path.is_file()}
            modified = {name for name in kernels if kernels[name] != saved['kernel_sha256'][name]}
            assert modified == {patch.MEGA, patch.PHASE}
            manifest = dict(saved, push_only_diagnostic=True,
                diagnostic_description='Skip both final combine_reduce calls; retain original push loop, publication and cleanup; add local PushOnlyDrain',
                original_kernel_sha256=saved['kernel_sha256'], kernel_sha256=kernels,
                reused_extension_sha256=digest(target / LIBRARY),
                patch_script_sha256=digest(Path(patch.__file__)))
            (target / 'ep32-build-source.json').write_text(json.dumps(manifest, indent=2))
        manifest = verify(variant)
        work = ROOT / (TARGETS[variant] + '-ep16-work')
        for sub, source in [('install', ROOT / 'install'),
                            ('TileXR/include/tilexr', ROOT / (patch.SOURCES[variant] + '-ep16-work/TileXR/include/tilexr')),
                            ('TileXR/include/deep_gemm', target / 'deep_gemm/include/deep_gemm')]:
            assert source.is_dir()
            link = work / sub
            link.parent.mkdir(parents=True, exist_ok=True)
            if link.is_symlink():
                assert link.resolve() == source.resolve()
            else:
                assert not link.exists()
                link.symlink_to(source.resolve(), target_is_directory=True)
        identities[variant] = dict(revision=pin, diagnostic_kernel_sha256=expected[variant]['diagnostic'],
                                   reused_extension_sha256=manifest['reused_extension_sha256'], source_formats=formats)
    base = ROOT / 'tokenmajor1216/ep16/recipe'
    bench, correctness = patch.patch_benchmark((base / 'bench.py').read_text())
    launcher = (base / 'run-case.sh').read_text()
    entries = ''
    for variant, target in TARGETS.items():
        prefix = 'pr3' if variant == 'original' else 'sentinel'
        options = '()' if variant == 'original' else '(--sentinel)'
        entries += f'    {prefix}-16p-bs256-tilexr1216-pushonly1217ram-{variant}-*) snapshot="$result/{target}"; work="$result/{target}-ep16-work"; options={options} ;;\n'
    launcher = patch.once(launcher, 'case "$case_name" in\n', 'case "$case_name" in\n' + entries)
    launcher = patch.once(launcher, 'export DG_JIT_CACHE_DIR="$work/jit"',
                          'export DG_JIT_CACHE_DIR="${MEGAMOE_JIT_RAM_DIR:-$work/jit}"')
    assert sp.run(['bash', '-n'], input=launcher, text=True, capture_output=True).returncode == 0
    original_runtime = node_case.RUNTIME.read_bytes()
    assert patch.sha(original_runtime) == '8f319929a797e44a2dd14da1ef0bec9f1bcc756c0f5a5c73213b12ec57a06926', 'ORIGINAL_RUNTIME_IDENTITY'
    ram_runtime = patch.once(original_runtime.decode(), 'size=512m tmpfs "$root/dev/shm"',
                             'size=32g tmpfs "$root/dev/shm"')
    assert sp.run(['bash', '-n'], input=ram_runtime, text=True, capture_output=True).returncode == 0
    generated = {'bench.py': bench, 'correctness_bench.py': correctness, 'run-case.sh': launcher,
                 'run-env.sh': (base / 'run-env.sh').read_text(), 'run-image-pushonly1217.sh': ram_runtime}
    for name, text in generated.items():
        path = RECIPE / name
        if path.exists():
            assert path.read_text() == text, 'EXISTING_PUSH_ONLY_RECIPE_DIFFERS'
        else:
            path.write_text(text)
    for variant, target in TARGETS.items():
        names = make_bench.phase_names(ROOT / target / patch.PHASE)
        assert names['65'] == 'PushOnlyDrain'
        (RECIPE / ('phase-names-' + variant + '.json')).write_text(json.dumps(names, indent=2))
    plan = dict(revisions=PINS, source_variants=TARGETS, identities=identities, world_size=16, bs=256,
        backend='mte', routing='balanced', mode='LL1 combine-only push-only diagnostic',
        hidden=5120, intermediate=2304, experts=384, topk=6, shared=1, expert_rows=64,
        receive_layouts=dict(original='slot-major', fused='slot-major', tokenmajor='token-major'),
        payload_check='all routed BF16 elements; no reduced output or sentinel restore expected',
        receive_initialization='active routed bank reset before every timed launch for all variants',
        compilation_storage='private 32GiB image /dev/shm; JIT and TMPDIR in RAM; original shared runtime unchanged',
        original_runtime_sha256=patch.sha(original_runtime),
        performance=dict(warmups=10, rounds=30, repeats=3, phase_trace=False, output_check=False),
        profiling=dict(warmups=2, rounds=1, payload_check='last iteration'),
        correctness=dict(warmups=0, rounds=4, payload_check='every iteration'),
        generated={name: digest(RECIPE / name) for name in generated})
    (RECIPE / 'benchmark-plan.json').write_text(json.dumps(plan, indent=2))
    return dict(stage='EP16_RECIPE_READY', push_only=True, revisions=PINS, world_size=16,
                identities=identities, bench_sha256=plan['generated']['bench.py'])


def validate(config):
    folder = ROOT / config['case'] / ('node' + str(config['rank']))
    assert (folder / 'exit').read_text().strip() == '0'
    phase = config['phase']
    warmups, rounds = (0, 4) if phase == 'correctness' else (2, 1) if phase == 'profile' else (10, 30)
    for rank in range(8 * config['rank'], 8 * (config['rank'] + 1)):
        records = json.loads((folder / f'rank{rank:02d}.json').read_text())
        assert len(records) == warmups + rounds and sum(row['measured'] for row in records) == rounds
        assert all(row['rank'] == rank and row['world_size'] == 16 and row['tokens'] == 256
            and row['push_only'] and not row['output_checked'] and not row['tail_restore_checked']
            and row['sentinel'] == (config['variant'] != 'original') and not row['urma']
            and row['receive_layout'] == ('token-major' if config['variant'] == 'tokenmajor' else 'slot-major')
            and row['duration_us'] > 0 for row in records)
        checked = records if phase == 'correctness' else records[-1:] if phase == 'profile' else []
        assert all(row['payload_checked'] and row['mismatch'] == row['nan'] == 0
                   and row['payload_elements'] == 6 * 256 * 5120 and row['reduced_output_untouched'] for row in checked)
        if phase == 'correctness':
            assert [row['bank'] for row in records] == ([0] * 4 if config['variant'] == 'original' else [0, 1, 0, 1])
        if phase == 'profile':
            meta = json.loads((folder / f'rank{rank:02d}-phase.json').read_text())
            assert records[-1]['profiled'] and meta['complete'] and meta['dropped'] == 0
            assert meta['clock_alignment'] == records[-1]['alignment']
        else:
            assert not any(row['profiled'] for row in records)
        if phase == 'perf':
            assert not any(row['payload_checked'] for row in records)
    return dict(status='PASS', exit_code=0, ranks=8, phase_traces=8 if phase == 'profile' else 0,
                output_checked=False, payload_checked=phase != 'perf', push_only=True)


def run(config, existing=False):
    assert config['variant'] in PINS and config['rank'] in (0, 1)
    assert config['phase'] in ('correctness', 'profile', 'perf') and config['bs'] == 256 and config['backend'] == 'mte'
    assert len(config['nodes']) == 2 and config['nodes'] == sorted(set(config['nodes']))
    assert all(node in (65, 66, 67, 68) for node in config['nodes'])
    assert config['master'] == '7.248.102.' + str(config['nodes'][0])
    assert 63520 < config['port'] < 63600 and 2520 < config['domain'] < 2600
    prefix = 'pr3' if config['variant'] == 'original' else 'sentinel'
    assert config['case'].startswith(f'{prefix}-16p-bs256-tilexr1216-pushonly1217ram-{config["variant"]}-')
    assert config['case'].endswith('-mte') and '/' not in config['case']
    plan = json.loads((RECIPE / 'benchmark-plan.json').read_text())
    assert plan['revisions'] == PINS and all(digest(RECIPE / name) == value for name, value in plan['generated'].items())
    verify(config['variant'])
    identity = dict(case=config['case'], node_rank=config['rank'], revision=PINS[config['variant']],
                    variant=config['variant'], checked_at=datetime.datetime.now(datetime.timezone.utc).isoformat())
    if existing:
        return dict(identity, **validate(config))
    occupancy = node_case.occupancy()
    if set(occupancy.values()) != {'idle'}:
        return dict(identity, status='NOT_IDLE', exit_code=3, occupancy=occupancy)
    available_memory = next(int(line.split()[1]) * 1024 for line in Path('/proc/meminfo').read_text().splitlines()
                            if line.startswith('MemAvailable:'))
    assert available_memory >= 96 * 1024**3, 'INSUFFICIENT_MEMORY_FOR_PRIVATE_COMPILATION_STORAGE'
    folder = ROOT / config['case'] / ('node' + str(config['rank']))
    log = ROOT / 'logs' / (config['case'] + '-node' + str(config['rank']) + '.log')
    assert not folder.exists() and not log.exists(), 'EXISTING_CASE_NOT_REPLAYED'
    warmups, rounds, profile = (0, 4, 0) if config['phase'] == 'correctness' else (2, 1, 1) if config['phase'] == 'profile' else (10, 30, 0)
    env = dict(MEGAMOE_MASTER_ADDR=config['master'], MEGAMOE_BS=256, MEGAMOE_WARMUPS=warmups,
               MEGAMOE_ROUNDS=rounds, MEGAMOE_PROFILE=profile, MEGAMOE_CHECK_OUTPUT=int(config['phase'] != 'perf'),
               MEGAMOE_BENCH_FILE='correctness_bench.py' if config['phase'] == 'correctness' else 'bench.py',
               MEGAMOE_JIT_RAM_DIR='/dev/shm/pushonly1217ram/jit', TMPDIR='/dev/shm/pushonly1217ram/tmp')
    program = 'set -eo pipefail\nsource ' + shlex.quote(str(RECIPE / 'run-env.sh')) + '\n'
    program += 'export ' + ' '.join(key + '=' + shlex.quote(str(value)) for key, value in env.items()) + '\n'
    program += 'mkdir -p "$MEGAMOE_JIT_RAM_DIR" "$TMPDIR"\n'
    program += "python3 -c 'import shutil; assert shutil.disk_usage(\"/dev/shm\").total >= 32*1024**3, \"PRIVATE_RAM_FILESYSTEM_CAPACITY\"'\n"
    program += shlex.join(['bash', str(RECIPE / 'run-case.sh'), str(ROOT), str(config['rank']),
                          config['case'], str(config['port']), str(config['domain'])]) + '\n'
    with log.open('x') as output:
        execution = sp.run(['timeout', '-k', '20s', '620s', 'bash', str(RECIPE / 'run-image-pushonly1217.sh'), '/bin/bash', '-c', program],
                           stdout=output, stderr=sp.STDOUT, timeout=650)
    mounts = sum('/home/cyj/verified32-sentinel/.image-run.' in line for line in Path('/proc/self/mountinfo').read_text().splitlines())
    identity['temporary_mounts'] = mounts
    if execution.returncode:
        text = log.read_text(errors='replace')
        if (folder / 'run.log').exists():
            text += '\n' + (folder / 'run.log').read_text(errors='replace')
        errors = list(dict.fromkeys(line[:300] for line in text.splitlines() if any(word in line for word in
            ('RuntimeError:', 'AssertionError', 'Error:', 'fatal error:', 'PUSH_PAYLOAD_CHECK_FAILED'))))
        return dict(identity, status='FAIL', exit_code=execution.returncode, diagnostics=errors[:5])
    assert mounts == 0
    return dict(identity, **validate(config))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--prepare', action='store_true')
    parser.add_argument('--config-json')
    parser.add_argument('--verify-json')
    args = parser.parse_args()
    try:
        result = prepare() if args.prepare else run(json.loads(args.verify_json or args.config_json), bool(args.verify_json))
        print(json.dumps(result), flush=True)
        raise SystemExit(result.get('exit_code', 0))
    except Exception as error:
        import traceback
        frames = [dict(function=frame.name, line=frame.lineno) for frame in traceback.extract_tb(error.__traceback__)[-4:]]
        print(json.dumps(dict(stage='PUSH_ONLY_NODE_ERROR', error=type(error).__name__, detail=str(error)[:300], frames=frames)), flush=True)
        raise SystemExit(1)
