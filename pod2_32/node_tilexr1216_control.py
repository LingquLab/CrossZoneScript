"""用相同独立诊断输入对照旧Sentinel与新流水，保留packet摘要和实际失败。"""
import argparse
import json
from pathlib import Path

import make_bench
import node_tilexr_reduce1216 as candidate
from node_preload_diagnose import SNAPSHOT

ROOT = candidate.ROOT
RECIPE = ROOT / 'tilexr1216/diagnostic-recipe'


def setup():
    source = candidate.RECIPE
    bench = (source / 'correctness_bench.py').read_text()
    marker = "                    if mismatch or nan or tail_mismatch:\n                        raise RuntimeError(f'OUTPUT_CHECK_FAILED rank={rank} mismatch={mismatch} nan={nan} tail={tail_mismatch}')\n"
    replacement = '''                    local_bad = bool(mismatch or nan or tail_mismatch)
                    global_bad = torch.tensor([int(local_bad)], dtype=torch.int64)
                    dist.all_reduce(global_bad)
                    if local_bad:
'''
    replacement += SNAPSHOT
    replacement += '''                    if int(global_bad.item()):
                        raise RuntimeError(f'COLLECTIVE_OUTPUT_CHECK_FAILED rank={rank} local_bad={local_bad} mismatch={mismatch} nan={nan} tail={tail_mismatch}')
'''
    bench = make_bench.once(bench, marker, replacement)
    compile(bench, 'packet_diagnostic_bench.py', 'exec')
    launcher = (source / 'run-case.sh').read_text()
    launcher = make_bench.once(launcher, 'case "$case_name" in\n',
        'case "$case_name" in\n    sentinel-*-tilexr1216-oldcontrol-*) snapshot="$result/sentinel"; work="$result/sentinel-work"; options=(--sentinel) ;;\n')
    RECIPE.mkdir(parents=True, exist_ok=True)
    (RECIPE / 'correctness_bench.py').write_text(bench)
    (RECIPE / 'run-case.sh').write_text(launcher)
    (RECIPE / 'run-env.sh').write_text((source / 'run-env.sh').read_text())
    candidate.RECIPE = RECIPE


def run(node, kind):
    assert kind in ('oldcontrol', 'newcontrol')
    pin = candidate.CONTROLS['sentinel'] if kind=='oldcontrol' else candidate.PIN
    folder = ROOT / ('sentinel' if kind=='oldcontrol' else candidate.TARGET)
    candidate.verify_source(folder, pin)
    config = dict(case=f'sentinel-32p-bs256-tilexr1216-{kind}-packetdiag-mte', variant='sentinel',
        rank=node-65, bs=256, backend='mte', phase='correctness',
        port=63301 if kind=='oldcontrol' else 63302, domain=2341 if kind=='oldcontrol' else 2342)
    setup()
    output = ROOT / config['case'] / ('node'+str(node-65))
    if output.exists():
        assert (output / 'exit').is_file(), 'DIAGNOSTIC_STATE_UNRESOLVED'
        code = int((output / 'exit').read_text())
        result = candidate.validate_correctness(config, {}) if code==0 else dict(status='FAIL',exit_code=code)
    else:
        result = candidate.correctness(config)
    files = sorted(output.glob('rank[0-9][0-9]-failure.json'))
    samples = []
    for path in files[:2]:
        row = json.loads(path.read_text())
        row['packets'] = row['packets'][:1]
        samples.append(row)
    return dict(stage='TILEXR_REDUCE_CONTROL_RESULT', node=node, kind=kind, revision=pin,
        status=result['status'], inner_exit=result['exit_code'], snapshots=len(files), samples=samples,
        temporary_mounts=sum('/home/cyj/verified32-sentinel/.image-run.' in line
            for line in Path('/proc/self/mountinfo').read_text().splitlines()))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--node',type=int,choices=(65,66,67,68),required=True)
    parser.add_argument('--kind',choices=('oldcontrol','newcontrol'),required=True)
    args=parser.parse_args()
    print(json.dumps(run(args.node,args.kind)),flush=True)
