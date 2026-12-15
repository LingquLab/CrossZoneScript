"""Bounded evidence collection and an unchanged old-Sentinel correctness control."""
import argparse
import json
from pathlib import Path

import node_preload

ROOT = node_preload.ROOT
FAILED = 'sentinel-32p-bs256-routepreload1215-new-profile0-mte'


def collect(node):
    rank = node - 65
    folder = ROOT / FAILED / ('node' + str(rank))
    log = folder / 'run.log'
    rows = log.read_text(errors='replace').splitlines() if log.exists() else []
    errors = [row[:500] for row in rows if 'RuntimeError: OUTPUT_CHECK_FAILED' in row]
    records = []
    for row in rows:
        if row.startswith('{'):
            try:
                item = json.loads(row)
            except ValueError:
                continue
            if 'round' in item:
                records.append({key: item[key] for key in ('rank', 'round', 'bank', 'mismatch', 'nan', 'tail_mismatch') if key in item})
    kernels = []
    cache = ROOT / 'preload-work/jit'
    for path in sorted(cache.rglob('meta.json'), key=lambda p: p.stat().st_mtime, reverse=True)[:2]:
        meta = json.loads(path.read_text())
        kernels.append(dict(path=str(path.relative_to(cache)), bytes=path.stat().st_size,
                            meta_keys=sorted(meta.keys()), object_present=(path.parent / 'kernel.o').exists()))
    mounts = [line.split()[4] for line in Path('/proc/self/mountinfo').read_text().splitlines()
              if '/home/cyj/verified32-sentinel/.image-run.' in line]
    return dict(stage='PRELOAD_FAILURE_EVIDENCE', node=node, inner_exit=(folder / 'exit').read_text().strip(),
                output_errors=errors[:8], completed_records=records[:16],
                rank_files=len(list(folder.glob('rank[0-9][0-9].json'))),
                launch_markers=sum('COMBINE_ONLY_LAUNCH' in row for row in rows), jit=kernels, temporary_mounts=len(mounts))


def baseline(node):
    config = dict(case='sentinel-32p-bs256-routepreload1215-old-diagnostic1-mte', variant='sentinel',
                  bs=256, backend='mte', phase='profile', rank=node - 65, port=62640, domain=1890)
    node_preload.verify_source(ROOT / 'sentinel', node_preload.CONTROLS['sentinel'])
    path = ROOT / config['case'] / ('node' + str(config['rank']))
    if path.exists():
        result = node_preload.node_case.validate_result(config, dict(case_summary=True, exit_code=0, verified_existing=True))
    else:
        result = node_preload.node_case.run(config)
    if result.get('status') == 'PASS':
        for rank in range(config['rank'] * 8, config['rank'] * 8 + 8):
            records = json.loads((path / f'rank{rank:02d}.json').read_text())
            assert len(records) == 3 and all(row['mismatch'] == row['nan'] == row['tail_mismatch'] == 0 for row in records)
        result['checked_iterations_per_rank'] = 3
    return dict(result, node=node, stage='OLD_SENTINEL_SAME_CHECKER_CONTROL')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--node', type=int, choices=(65, 66, 67, 68), required=True)
    parser.add_argument('--baseline', action='store_true')
    args = parser.parse_args()
    try:
        print(json.dumps(baseline(args.node) if args.baseline else collect(args.node)), flush=True)
    except Exception as error:
        print(json.dumps(dict(stage='PRELOAD_DIAG_ERROR', node=args.node, error=type(error).__name__, detail=str(error)[:300])), flush=True)
        raise SystemExit(1)
