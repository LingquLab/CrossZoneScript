"""Two isolated 128B-marker controls; preserve the failed 512B snapshots."""
import argparse
import json
from pathlib import Path

import make_bench
import node_preload
from node_preload_diagnose import SNAPSHOT

ROOT = node_preload.ROOT
VARIANTS = {
    'old128': dict(revision='d44952e21b1c589fb1398fc51393fc929098a18f', branch='codex/megamoe-sentinel-arrival128', target='sentinel128'),
    'new128': dict(revision='eebbed9aa97f2c33cca55ffa4155ef1a359bb8b3', branch='codex/megamoe-sentinel-route-preload', target='preload128'),
}


def select(variant):
    assert variant in VARIANTS
    settings = VARIANTS[variant]
    recipe = ROOT / 'routepreload1215/arrival128' / variant / 'recipe'
    node_preload.RECIPE = recipe
    node_preload.PIN = settings['revision']
    node_preload.TARGET = settings['target']
    node_preload.node_case.RECIPE = recipe
    return settings, recipe


def build(variant):
    settings, recipe = select(variant)
    node_preload.build()
    bench = (recipe / 'bench.py').read_text()
    bench = make_bench.once(bench, '255::256', '63::64')
    bench = make_bench.once(bench, 'stats_sum=int(stats.sum().item()),',
                            'sentinel_packet_bytes=128, stats_sum=int(stats.sum().item()),')
    marker = '                    if mismatch or nan or tail_mismatch:\n'
    snapshot = SNAPSHOT.replace("gm[:topk,:255].view(torch.int16) != gm_expected[:,:255].view(torch.int16)",
        "gm[:topk, torch.arange(256) % 64 != 63].contiguous().view(torch.int16) != gm_expected[:, torch.arange(256) % 64 != 63].contiguous().view(torch.int16)")
    bench = make_bench.once(bench, marker, marker + snapshot)
    failure = "                        raise RuntimeError(f'OUTPUT_CHECK_FAILED rank={rank} mismatch={mismatch} nan={nan} tail={tail_mismatch}')"
    bench = make_bench.once(bench, failure, '''                    any_failure = torch.tensor(int(bool(mismatch or nan or tail_mismatch)), dtype=torch.int32)
                    dist.all_reduce(any_failure, op=dist.ReduceOp.MAX)
                    if any_failure.item():
                        raise RuntimeError(f'OUTPUT_CHECK_FAILED rank={rank} iteration={iteration} mismatch={mismatch} nan={nan} tail={tail_mismatch}')''')
    compile(bench, '<arrival128-correctness>', 'exec')
    (recipe / 'bench.py').write_text(bench)
    plan = json.loads((recipe / 'benchmark-plan.json').read_text())
    plan.update(marker_bytes=128, variant=variant, check_output='every correctness iteration, all 80 markers',
                bench_sha256=node_preload.sha(recipe / 'bench.py'))
    (recipe / 'benchmark-plan.json').write_text(json.dumps(plan, indent=2))
    print(json.dumps(dict(stage='ARRIVAL128_NODE_READY', variant=variant, revision=settings['revision'],
                          marker_bytes=128, target=settings['target'], bench_sha256=plan['bench_sha256'])), flush=True)


def run(config, verify=False):
    settings, recipe = select(config['variant'])
    assert config['bs'] == 256 and config['backend'] == 'mte' and config['phase'] in ('profile', 'perf')
    assert config['case'].startswith('sentinel-32p-bs256-routepreload1215-new-arrival128-')
    assert config['variant'] in config['case']
    node_preload.verify_source(ROOT / settings['target'], settings['revision'])
    plan = json.loads((recipe / 'benchmark-plan.json').read_text())
    assert plan['marker_bytes'] == 128 and plan['candidate_revision'] == settings['revision']
    assert plan['bench_sha256'] == node_preload.sha(recipe / 'bench.py')
    path = ROOT / config['case'] / ('node' + str(config['rank']))
    if path.exists():
        if (path / 'exit').read_text().strip() != '0':
            result = dict(status='FAIL', exit_code=int((path / 'exit').read_text()), existing=True)
        else:
            result = node_preload.node_case.validate_result(config, dict(case_summary=True, exit_code=0, existing=True))
    else:
        assert not verify, 'MISSING_CACHED_RESULT'
        result = node_preload.node_case.run(config)
    if result.get('status') == 'PASS':
        for rank in range(config['rank'] * 8, config['rank'] * 8 + 8):
            rows = json.loads((path / f'rank{rank:02d}.json').read_text())
            assert all(row['sentinel_packet_bytes'] == 128 for row in rows)
            if config['phase'] == 'profile':
                assert len(rows) == 3 and all(row['mismatch'] == row['nan'] == row['tail_mismatch'] == 0 for row in rows)
                result['checked_iterations_per_rank'] = 3
    failures = sorted(path.glob('rank[0-9][0-9]-failure.json'))
    sample = json.loads(failures[0].read_text()) if failures else None
    if sample: sample['packets'] = sample['packets'][:1]
    return dict(result, variant=config['variant'], revision=settings['revision'], marker_bytes=128,
                failure_snapshots=len(failures), failure_sample=sample)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--build', choices=tuple(VARIANTS))
    parser.add_argument('--config-json')
    parser.add_argument('--verify-json')
    args = parser.parse_args()
    try:
        if args.build:
            build(args.build)
        else:
            result = run(json.loads(args.verify_json or args.config_json), bool(args.verify_json))
            print(json.dumps(result), flush=True)
            raise SystemExit(result['exit_code'])
    except Exception as error:
        print(json.dumps(dict(stage='ARRIVAL128_NODE_ERROR', error=type(error).__name__, detail=str(error)[:300])), flush=True)
        raise SystemExit(1)
