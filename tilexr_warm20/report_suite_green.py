"""只导出六组测试的精简状态和已完成时延，不返回配置正文或原始大日志。"""
import json
from pathlib import Path
import sys

folder = Path(__file__).resolve().parent
sys.path.insert(0, str(folder))
from plan import BASE, REVISION

path = Path(BASE) / 'suite-six-scenarios-v1/state.json'
suite = json.loads(path.read_text(encoding='utf-8'))
assert suite['revision'] == REVISION
out = dict(read_only=True, new_benchmark_started=False, phase=suite['phase'], revision=REVISION,
           measurement=dict(bytes=512, alignment_bytes=512, warmup_iterations=20, measured_iterations=80), cases=[])
for case in suite['cases']:
    record = case.get('result', {})
    item = dict(name=case['name'], status=case['status'], world=case['world'], selected=record.get('selected', []),
                phase=record.get('phase'), ranks_verified=record.get('ranks_verified', 0),
                address_alignment_verified=record.get('address_alignment_verified', False),
                cleanup_confirmed=bool(record.get('cleanup')) and all(row.get('owned_remaining') == 0 for row in record['cleanup']),
                performance_contended=record.get('performance_contended', False), timing=[])
    if case['status'] == 'PASS':
        for row in record.get('cases', []):
            sample = {key: row[key] for key in ('peer', 'mean_us', 'p50_us', 'p95_us', 'min_us', 'max_us', 'samples', 'iterations') if key in row}
            sample['target_local_device'] = row['peer'] if case['world'] == 8 else row['peer'] - 8
            item['timing'].append(sample)
    out['cases'].append(item)
out['evidence_saved'] = str(path)
text = json.dumps(out)
assert len(text.encode()) < 12000
print(text)
