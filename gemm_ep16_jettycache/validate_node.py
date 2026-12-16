"""释放设备后核对本机八个 rank 的完整结果、采样数量和统计一致性。"""
import hashlib
import json
from pathlib import Path
import statistics
import sys

root, name, index = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])
record = dict(verified=False, verified_ranks=[], metric_digests={}, summaries=[])
try:
    expected = set(range(index*8, (index+1)*8))
    directories = sorted((root/name).glob('rank*'))
    assert {int(p.name[4:]) for p in directories} == expected
    for path in directories:
        rank = int(path.name[4:])
        manifest = json.loads((path/'manifest.json').read_text())
        assert manifest['rank'] == rank and manifest['spec']['world'] == 16
        assert manifest['arguments']['warmups'] == 10 and manifest['arguments']['samples'] == 30
        assert manifest['clock_backend'] == 'tilexr'
        for relative, digest in manifest['source_sha256'].items():
            assert hashlib.sha256((root/'src'/relative).read_bytes()).hexdigest() == digest
        summary = json.loads((path/'summary.json').read_text())
        assert len(summary) == 3 and {s['case'] for s in summary} == {'mem','urma','hybrid'}
        for mode in ['mem','urma','hybrid']:
            entry = next(s for s in summary if s['case'] == mode)
            assert entry['status'] == 'PASS' and entry['samples'] == 30 and entry['bytes_per_rank'] == 983040
            samples = [json.loads(line) for line in (path/(mode+'.jsonl')).read_text().splitlines()]
            assert len(samples) == 30
            assert {r['rank_sample']['iteration'] for r in samples} == set(range(10,40))
            profile = json.loads((path/(mode+'-profile0.json')).read_text())
            assert profile['rank_sample']['iteration'] == 40
            for sample in samples+[profile]:
                assert sample['rank_sample']['rank'] == rank and sample['rank_sample']['valid'] is True
                assert len(sample['ticks']) == 16 and all(t[1] > t[0] > 0 for t in sample['ticks'])
                if 'metrics' in sample:
                    metrics = sample['metrics']
                    assert metrics['global_us'] > 0
                    assert abs(metrics['gbps_per_rank']-983040/(metrics['global_us']*1000)) < 1e-8
            for key in ['global_us','gbps_per_rank','event_max_us']:
                assert abs(statistics.median(s['metrics'][key] for s in samples)-entry['performance'][key]['p50']) < 1e-8
            trace = json.loads((path/(mode+'-trace0.json')).read_text())
            assert trace['traceEvents']
            record['metric_digests'][str(rank)+':'+mode] = hashlib.sha256(json.dumps([s['metrics'] for s in samples],sort_keys=True).encode()).hexdigest()
        record['verified_ranks'].append(rank)
        record['summaries'].append(summary)
    record['verified'] = True
except Exception as exc:
    record['validation_error'] = type(exc).__name__+': '+str(exc)[:200]
print(json.dumps(record))
