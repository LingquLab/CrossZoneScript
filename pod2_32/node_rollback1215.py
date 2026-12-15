"""撤回本轮隔离实验，恢复原测试口径，仅复测原有两版 BS256 MTE。"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil

import make_bench
import node_build
import node_case
import node_pause_large as scoped_stop

ROOT = node_case.ROOT
SCOPE = ROOT / 'routepreload1215'
RECIPE = ROOT / 'rollback1215/recipe'
PINS = dict(original=node_build.BASELINE, sentinel=node_build.SENTINEL)


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def verify_source(variant):
    folder = ROOT / variant
    manifest = json.loads((folder / 'ep32-build-source.json').read_text())
    assert manifest['original_revision'] == PINS[variant] and manifest['tilexr'] == node_build.TILE_PIN
    assert all(digest(folder / name) == value for name, value in manifest['kernel_sha256'].items())
    assert (folder / 'deep_gemm/_C.cpython-312-aarch64-linux-gnu.so').is_file()
    return manifest


def stop_experiment():
    SCOPE.mkdir(exist_ok=True)
    (SCOPE / 'WITHDRAWN').write_text('Withdrawn by user; no more preload or arrival128 tests.\n')
    scripts = {str(SCOPE / 'recipe/node_preload.py'), str(SCOPE / 'recipe/run-case.sh'),
               str(SCOPE / 'recipe/bench.py'), str(SCOPE / 'diagnostic-recipe/run-case.sh'),
               str(SCOPE / 'diagnostic-recipe/bench.py'), str(SCOPE / 'arrival128/node_arrival128.py')}
    for variant in ('old128', 'new128'):
        scripts |= {str(SCOPE / 'arrival128' / variant / 'recipe' / name) for name in ('run-case.sh', 'bench.py')}
    matches = lambda args: any(arg in scripts for arg in args)
    snapshot = scoped_stop.processes()
    selected = {pid for pid, row in snapshot.items() if pid != os.getpid() and matches(row['args'])}
    while True:
        children = {pid for pid, row in snapshot.items() if row['ppid'] in selected}
        if children <= selected: break
        selected |= children
    stages = set()
    for pid in selected:
        try:
            root = (Path('/proc') / str(pid) / 'root').resolve(strict=True)
            if root.name == 'rootfs' and root.parent.parent == Path('/home/cyj/verified32-sentinel') and root.parent.name.startswith('.image-run.'):
                stages.add(root.parent)
        except OSError:
            pass
    assert not scoped_stop.terminate(snapshot, selected), 'EXPERIMENT_PROCESSES_REMAIN'
    if stages:
        import sys
        sys.path.insert(0, str(ROOT / 'recipe'))
        import cleanup_image
        for stage in stages:
            assert cleanup_image.cleanup(stage)['after'] == 0, 'EXPERIMENT_MOUNTS_REMAIN'
    assert not any(matches(row['args']) for pid, row in scoped_stop.processes().items() if pid != os.getpid())
    retired = []
    for name in ('preload', 'sentinel128', 'preload128'):
        source, target = ROOT / name, ROOT / (name + '.withdrawn-rollback1215')
        if source.exists():
            assert not target.exists(), 'WITHDRAWN_SNAPSHOT_CONFLICT'
            source.rename(target)
        assert not source.exists()
        if target.exists(): retired.append(target.name)
    return dict(terminated=len(selected), retired=retired)


def setup():
    stopped = stop_experiment()
    for variant in PINS: verify_source(variant)
    original = node_build.SOURCE / 'scripts/profiling/combine_only'
    bench_source, launcher_source = (original / 'bench.py').read_text(), (original / 'run-case.sh').read_text()
    assert hashlib.sha256(bench_source.encode()).hexdigest() == 'a030943e18e5922d56fe9d2db94acd8c62db4b2c2a7a4416582424f7c012baca'
    assert hashlib.sha256(launcher_source.encode()).hexdigest() == '95cd8c4a052f3f8809800f2b696f9d888d09020cb7f422bc51d5c739d98c5821'
    bench, launcher = make_bench.bench32(bench_source), make_bench.launcher32(launcher_source)
    # matrix01 的原入口只接受 BS32–256；后续大 BS 实验扩展了 CLI 枚举。
    bench = make_bench.once(bench, 'choices=(32, 64, 128, 256, 512, 1024)', 'choices=(32, 64, 128, 256)')
    plan = json.loads((ROOT / 'recipe/benchmark-plan.json').read_text())
    assert plan['generated']['bench.py'] == hashlib.sha256(bench.encode()).hexdigest(), 'ORIGINAL_BENCH_IDENTITY_MISMATCH'
    assert plan['generated']['run-case.sh'] == hashlib.sha256(launcher.encode()).hexdigest(), 'ORIGINAL_LAUNCHER_IDENTITY_MISMATCH'
    RECIPE.mkdir(parents=True, exist_ok=True)
    content = {'bench.py': bench, 'run-case.sh': launcher,
               'run-env.sh': (ROOT / 'recipe/run-env.sh').read_text()}
    # 恢复本轮活动 recipe；历史诊断和失败结果另存，不参与复测。
    active = SCOPE / 'recipe'
    backup = SCOPE / 'withdrawn-recipe-files'
    backup.mkdir(exist_ok=True)
    for folder in (RECIPE, active):
        folder.mkdir(parents=True, exist_ok=True)
        for name, text in content.items():
            path = folder / name
            if folder == active and path.exists() and path.read_text() != text:
                saved = backup / name
                if not saved.exists(): shutil.copy2(path, saved)
            path.write_text(text)
    plan.update(rollback=True, revisions=PINS, bs=256, backend='mte', routing='balanced',
                check_output='original: final profiling iteration only', performance_repeats=3)
    (RECIPE / 'benchmark-plan.json').write_text(json.dumps(plan, indent=2))
    for variant in PINS:
        names = make_bench.phase_names(ROOT / variant / 'deep_gemm/include/deep_gemm/ep64_dispatch/phase_trace.hpp')
        (RECIPE / ('phase-names-' + variant + '.json')).write_text(json.dumps(names, indent=2))
    mounts = sum('/home/cyj/verified32-sentinel/.image-run.' in row for row in Path('/proc/self/mountinfo').read_text().splitlines())
    assert mounts == 0, 'TEMPORARY_MOUNTS_REMAIN'
    return dict(stage='ROLLBACK_NODE_READY', **stopped, revisions=PINS, temporary_mounts=mounts,
                bench_sha256=digest(RECIPE / 'bench.py'), launcher_sha256=digest(RECIPE / 'run-case.sh'),
                baseline_recipe_hashes_match=True, check_output='last profiling iteration only')


def run(config):
    assert config['variant'] in PINS and config['bs'] == 256 and config['backend'] == 'mte'
    assert '-rollback1215-' in config['case']
    verify_source(config['variant'])
    plan = json.loads((RECIPE / 'benchmark-plan.json').read_text())
    assert digest(RECIPE / 'bench.py') == plan['generated']['bench.py']
    assert digest(RECIPE / 'run-case.sh') == plan['generated']['run-case.sh']
    node_case.RECIPE = RECIPE
    result = node_case.run(config)
    return dict(result, revision=PINS[config['variant']])


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--setup', action='store_true')
    parser.add_argument('--config-json')
    parser.add_argument('--verify-json')
    args = parser.parse_args()
    try:
        if args.setup:
            result = setup()
        elif args.verify_json:
            config = json.loads(args.verify_json)
            node_case.RECIPE = RECIPE
            verify_source(config['variant'])
            result = node_case.validate_result(config, dict(exit_code=0, verified_existing=True))
        else:
            result = run(json.loads(args.config_json))
        print(json.dumps(result), flush=True)
        raise SystemExit(result.get('exit_code', 0))
    except Exception as error:
        print(json.dumps(dict(stage='ROLLBACK_NODE_ERROR', error=type(error).__name__, detail=str(error)[:300])), flush=True)
        raise SystemExit(1)
