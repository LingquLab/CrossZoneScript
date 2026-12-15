"""Build and validate the pinned route-preload candidate under /home/cyj only."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess as sp
import tarfile

import make_bench
import node_build
import node_case

ROOT = node_case.ROOT
RECIPE = ROOT / 'routepreload1215/recipe'
PIN = 'e0de0a331975f414fa5b43b692c909920035ae66'
TARGET = 'preload'
CONTROLS = dict(original=node_build.BASELINE, sentinel=node_build.SENTINEL)
node_case.RECIPE = RECIPE


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def verify_source(folder, pin):
    saved = json.loads((folder / 'ep32-build-source.json').read_text())
    assert saved['original_revision'] == pin and saved['tilexr'] == node_build.TILE_PIN
    assert all(sha(folder / name) == digest for name, digest in saved['kernel_sha256'].items())
    return saved


def build():
    for variant, pin in CONTROLS.items():
        verify_source(ROOT / variant, pin)
        assert (ROOT / variant / 'deep_gemm/_C.cpython-312-aarch64-linux-gnu.so').is_file()
    receipt = json.loads((RECIPE / 'candidate-source.json').read_text())
    archive = RECIPE / 'candidate.tar'
    assert receipt['revision'] == PIN and receipt['download_zone'] == 'green'
    assert sha(archive) == receipt['archive_sha256']
    target = ROOT / TARGET
    if (target / 'ep32-build-source.json').exists():
        verify_source(target, PIN)
    else:
        assert not target.exists(), 'EXISTING_UNVERIFIED_PRELOAD_SOURCE'
        target.mkdir()
        with tarfile.open(archive) as tar:
            for member in tar:
                assert member.isfile() or member.isdir(), 'UNEXPECTED_CANDIDATE_MEMBER'
                path = target / member.name
                assert path.resolve().is_relative_to(target) and not member.name.startswith('/')
                if member.isdir():
                    path.mkdir(parents=True, exist_ok=True)
                else:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with tar.extractfile(member) as src, path.open('wb') as dst:
                        shutil.copyfileobj(src, dst)
                    path.chmod(member.mode & 0o777)
        for name in ('deep-jit', 'magic_enum'):
            dest = target / 'third-party' / name
            assert not dest.exists() or not any(dest.iterdir())
            if dest.exists(): dest.rmdir()
            shutil.copytree(node_build.SOURCE / 'third-party' / name, dest,
                            ignore=shutil.ignore_patterns('.git', '__pycache__'))
        kernels = {str(p.relative_to(target)): sha(p) for p in (target / 'deep_gemm/include').rglob('*') if p.is_file()}
        change = node_build.change
        bridge = target / 'csrc/backends/tilexr_dispatch.hpp'
        text = change(bridge.read_text(), '(args->ranks == 8 or args->ranks == 16)',
                      '(args->ranks == 8 or args->ranks == 16 or args->ranks == 32)')
        bridge.write_text(change(text, 'needs EP8/16 and', 'needs EP8/16/32 and'))
        api = target / 'csrc/apis/mega_moe.hpp'
        text = change(api.read_text(), '(peers.size() == 8 or peers.size() == 16)',
                      '(peers.size() == 8 or peers.size() == 16 or peers.size() == 32)')
        api.write_text(change(text, 'config.num_ranks == 16 or config.num_ranks == 2 * kNumAICores',
                             'config.num_ranks == 16 or config.num_ranks == 32 or config.num_ranks == 2 * kNumAICores'))
        clock = target / 'csrc/apis/tilexr_clock.hpp'
        clock.write_text(change(clock.read_text(), '(world == 8 || world == 16)', '(world == 8 || world == 16 || world == 32)'))
        aclnn = target / 'csrc/apis/aclnn.hpp'
        text = change(aclnn.read_text(), '#include <aclnnop/aclnn_gemm_syrk.h>\n', '')
        start = text.index('static void batched_syrk(')
        end = text.index('\nstatic void batched_symm(', start)
        text = text[:start] + 'static void batched_syrk(const torch::Tensor&, const torch::Tensor&) {\n    throw std::runtime_error("batched_syrk unsupported by CANN 9.2.1");\n}\n' + text[end:]
        aclnn.write_text(text)
        assert all(sha(target / name) == digest for name, digest in kernels.items())
        manifest = dict(original_revision=PIN, tilexr=node_build.TILE_PIN, kernel_sha256=kernels,
                        local_host_changes=['EP32 TileXR guards', 'EP32 borrowed clock mailbox', 'CANN921 batched_syrk unavailable'],
                        archive_sha256=receipt['archive_sha256'])
        (target / 'ep32-build-source.json').write_text(json.dumps(manifest, indent=2))
    library = target / 'deep_gemm/_C.cpython-312-aarch64-linux-gnu.so'
    if not library.exists():
        assert node_build.run_build(TARGET, target), 'CANDIDATE_HOST_BUILD_FAILED'
    assert library.is_file()
    saved = verify_source(target, PIN)
    source = node_build.SOURCE / 'scripts/profiling/combine_only'
    bench_source, launcher_source = (source / 'bench.py').read_text(), (source / 'run-case.sh').read_text()
    assert hashlib.sha256(bench_source.encode()).hexdigest() == 'a030943e18e5922d56fe9d2db94acd8c62db4b2c2a7a4416582424f7c012baca'
    assert hashlib.sha256(launcher_source.encode()).hexdigest() == '95cd8c4a052f3f8809800f2b696f9d888d09020cb7f422bc51d5c739d98c5821'
    bench = make_bench.bench32(bench_source)
    bench = make_bench.once(bench, 'if args.check_output and iteration == args.warmups + args.rounds - 1:', 'if args.check_output:')
    (RECIPE / 'bench.py').write_text(bench)
    launcher = make_bench.launcher32(launcher_source)
    launcher = make_bench.once(launcher, 'case "$case_name" in\n', 'case "$case_name" in\n    sentinel-*-new-*) snapshot="$result/' + TARGET + '"; work="$result/' + TARGET + '-work"; options=(--sentinel) ;;\n')
    assert sp.run(['bash', '-n'], input=launcher, text=True, capture_output=True).returncode == 0
    (RECIPE / 'run-case.sh').write_text(launcher)
    (RECIPE / 'run-env.sh').write_text((ROOT / 'recipe/run-env.sh').read_text())
    for variant in ('original', 'sentinel', 'preload'):
        names = make_bench.phase_names(ROOT / variant / 'deep_gemm/include/deep_gemm/ep64_dispatch/phase_trace.hpp')
        (RECIPE / ('phase-names-' + variant + '.json')).write_text(json.dumps(names, indent=2))
    plan = dict(candidate_revision=PIN, controls=CONTROLS, candidate_kernel_sha256=saved['kernel_sha256'],
                world_size=32, bs=256, backend='mte', mode='LL1 combine-only', routing='balanced_route_ids, unchanged',
                hidden=5120, intermediate=2304, experts=384, topk=6, shared=1,
                performance=dict(warmups=10, rounds=30, repeats=3, phase_trace=False),
                profiling=dict(warmups=2, rounds=1, output_check='all three iterations'),
                bench_sha256=sha(RECIPE / 'bench.py'), launcher_sha256=sha(RECIPE / 'run-case.sh'))
    (RECIPE / 'benchmark-plan.json').write_text(json.dumps(plan, indent=2))
    print(json.dumps(dict(stage='PRELOAD_BUILD_READY', revision=PIN, library_sha256=sha(library),
                          native_kernel_sources='PINNED_UNMODIFIED', bench_sha256=plan['bench_sha256'])), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--build', action='store_true')
    parser.add_argument('--config-json')
    parser.add_argument('--verify-json')
    args = parser.parse_args()
    if args.build:
        build()
        return 0
    config = json.loads(args.verify_json or args.config_json)
    assert config['bs'] == 256 and config['backend'] == 'mte' and 'routepreload1215' in config['case']
    assert config['variant'] in ('original', 'sentinel', 'preload')
    source = ROOT / config['variant']
    verify_source(source, PIN if config['variant'] == 'preload' else CONTROLS[config['variant']])
    result = (node_case.validate_result(config, dict(case_summary=True, case=config['case'], node_rank=config['rank'], exit_code=0))
              if args.verify_json else node_case.run(config))
    if result.get('status') == 'PASS' and config['phase'] == 'profile':
        folder = ROOT / config['case'] / ('node' + str(config['rank']))
        for rank in range(config['rank'] * 8, config['rank'] * 8 + 8):
            records = json.loads((folder / f'rank{rank:02d}.json').read_text())
            assert len(records) == 3 and all(row['mismatch'] == row['nan'] == row['tail_mismatch'] == 0 for row in records)
        result['checked_iterations_per_rank'] = 3
    print(json.dumps(dict(result, revision=PIN, variant=config['variant'])), flush=True)
    return result['exit_code']


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print(json.dumps(dict(stage='PRELOAD_NODE_ERROR', error=type(error).__name__, detail=str(error)[:300])), flush=True)
        raise SystemExit(1)
