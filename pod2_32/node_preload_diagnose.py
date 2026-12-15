"""Bounded evidence collection and an unchanged old-Sentinel correctness control."""
import argparse
import json
import hashlib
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


SNAPSHOT = '''                        bad = actual.view(torch.int16) != expected.view(torch.int16)
                        packet_ids = torch.nonzero(bad.reshape(tokens, hidden // 256, 256).any(-1), as_tuple=False)
                        snapshots = []
                        points = [0, 1, 62, 63, 64, 65, 126, 127, 128, 129, 190, 191, 192, 193, 254, 255]
                        for bad_token, packet in packet_ids[:8].tolist():
                            begin = packet * 256
                            a = actual[bad_token, begin:begin + 256].contiguous()
                            e = expected[bad_token, begin:begin + 256].contiguous()
                            gm = banks[bank, :, bad_token, begin:begin + 256].cpu().contiguous()
                            incoming = local_routes[bad_token] // local_experts
                            gm_expected = torch.stack([((rank * 3 + bad_token * 5 + slot * 7 + int(incoming[slot]) * 13 + iteration * 11 + indices[begin:begin+256]) % 31 - 15).to(torch.bfloat16) for slot in range(topk)])
                            snapshots.append(dict(token=bad_token, packet=packet,
                                mismatch_per128=(a.view(torch.int16) != e.view(torch.int16)).reshape(4,64).sum(1).tolist(),
                                nan_per128=a.isnan().reshape(4,64).sum(1).tolist(),
                                actual_bits=a.view(torch.int16)[points].tolist(), expected_bits=e.view(torch.int16)[points].tolist(),
                                gm_nan_per128=gm.isnan().reshape(topk+shared,4,64).sum(2).tolist(),
                                gm_non_tail_mismatch=(gm[:topk,:255].view(torch.int16) != gm_expected[:,:255].view(torch.int16)).sum(1).tolist()))
                        diagnostic = dict(rank=rank, iteration=iteration, bank=bank, mismatch=mismatch, nan=nan,
                                          tail_mismatch=tail_mismatch, bad_packets=len(packet_ids), packets=snapshots)
                        (args.output / f'rank{rank:02d}-failure.json').write_text(json.dumps(diagnostic))
                        if capture_trace:
                            export_trace(phase, args.output / f'rank{rank:02d}-failure-phase.npy', 'combine', clock_alignment=alignment)
'''


def diagnostic_recipe():
    source = node_preload.RECIPE
    target = ROOT / 'routepreload1215/diagnostic-recipe'
    target.mkdir(exist_ok=True)
    bench = (source / 'bench.py').read_text()
    assert hashlib.sha256(bench.encode()).hexdigest() == '81b729d30a92f8c06adb4e8e6939042828eaad152b729e3e6d7f7546b234f5c9'
    marker = '                    if mismatch or nan or tail_mismatch:\n'
    assert bench.count(marker) == 1
    bench = bench.replace(marker, marker + SNAPSHOT)
    compile(bench, '<preload-failure-snapshot>', 'exec')
    (target / 'bench.py').write_text(bench)
    for name in ('run-case.sh', 'run-env.sh'):
        (target / name).write_text((source / name).read_text())
    node_preload.node_case.RECIPE = target


def baseline(node, candidate=False):
    label = 'new-diagnostic2' if candidate else 'old-diagnostic1'
    variant = 'preload' if candidate else 'sentinel'
    config = dict(case='sentinel-32p-bs256-routepreload1215-' + label + '-mte', variant=variant,
                  bs=256, backend='mte', phase='profile', rank=node - 65, port=62641 if candidate else 62640, domain=1891 if candidate else 1890)
    node_preload.verify_source(ROOT / variant, node_preload.PIN if candidate else node_preload.CONTROLS['sentinel'])
    diagnostic_recipe()
    path = ROOT / config['case'] / ('node' + str(config['rank']))
    if path.exists():
        if (path / 'exit').read_text().strip() == '0':
            result = node_preload.node_case.validate_result(config, dict(case_summary=True, exit_code=0, verified_existing=True))
        else:
            result = dict(status='FAIL', exit_code=int((path / 'exit').read_text()), verified_existing=True)
    else:
        result = node_preload.node_case.run(config)
    if result.get('status') == 'PASS':
        for rank in range(config['rank'] * 8, config['rank'] * 8 + 8):
            records = json.loads((path / f'rank{rank:02d}.json').read_text())
            assert len(records) == 3 and all(row['mismatch'] == row['nan'] == row['tail_mismatch'] == 0 for row in records)
        result['checked_iterations_per_rank'] = 3
    files = sorted(path.glob('rank[0-9][0-9]-failure.json'))
    picked = json.loads(files[0].read_text()) if files else None
    if picked:
        picked['packets'] = picked['packets'][:2]
    return dict(result, node=node, stage='PRELOAD_DIAGNOSTIC_CASE', variant=variant,
                failure_snapshots=len(files), sample= picked)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--node', type=int, choices=(65, 66, 67, 68), required=True)
    parser.add_argument('--baseline', action='store_true')
    parser.add_argument('--candidate', action='store_true')
    args = parser.parse_args()
    try:
        print(json.dumps(baseline(args.node, args.candidate) if args.baseline or args.candidate else collect(args.node)), flush=True)
    except Exception as error:
        print(json.dumps(dict(stage='PRELOAD_DIAG_ERROR', node=args.node, error=type(error).__name__, detail=str(error)[:300])), flush=True)
        raise SystemExit(1)
