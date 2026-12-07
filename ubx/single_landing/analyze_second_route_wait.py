"""Compare two relay flag waits against receiver observations in saved candidate traces."""
import hashlib
import json
from pathlib import Path
import statistics

root = Path(r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace\ep32-single-local-direct-9d830aa-round59')
manifest = json.loads((root / 'ep32-local-direct-last-trace-manifest.json').read_text(encoding='utf-8'))
assert manifest['revision'] == '9d830aaae91cd01362568bde982f418c77f686cc'
assert len(manifest['traces']) == 128


def stats(values):
    return dict(mean=round(statistics.mean(values), 3), min=round(min(values), 3), max=round(max(values), 3))


cases = []
for bs in (32, 64, 128, 256):
    rows = []
    for item in manifest['traces']:
        if item['bs'] != bs:
            continue
        raw = (root / item['file']).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == item['sha256']
        trace = json.loads(raw)
        assert trace['metadata']['round'] == 59
        events = trace['traceEvents']
        source = item['rank'] % 16 ^ 2
        received = [e['ts'] for e in events if e.get('name') == 'route_peer_flag_observed'
                    and e.get('tid') == 40 + source and e.get('args', {}).get('peer_lane') == source]
        assert len(received) == 1
        for core in range(16, 40):
            waits = sorted((e for e in events if e.get('tid') == core and e.get('name') == 'route_peer_flag_wait'
                            and e.get('ph') == 'X'), key=lambda e: e['ts'])
            loads = sorted((e for e in events if e.get('tid') == core and e.get('name') == 'route_relay_load_issue'
                            and e.get('ph') == 'X'), key=lambda e: e['ts'])
            assert len(waits) == len(loads) == 2
            rows.append({'rank': item['rank'], 'core': core, 'first_wait_us': waits[0]['dur'],
                         'first_load_issue_us': loads[0]['dur'], 'second_wait_us': waits[1]['dur'],
                         'observation_gap_us': waits[1]['ts'] + waits[1]['dur'] - waits[0]['ts'] - waits[0]['dur'],
                         'receiver_lead_us': waits[1]['ts'] - received[0],
                         'second_begin_us': waits[1]['ts'], 'receiver_observed_us': received[0]})
    assert len(rows) == 32 * 24
    case = {'bs': bs, 'relay_samples': len(rows)}
    for key in ('first_wait_us', 'first_load_issue_us', 'second_wait_us', 'observation_gap_us'):
        case[key] = stats([row[key] for row in rows])
    ready = [row for row in rows if row['receiver_lead_us'] >= 0]
    case['receiver_already_observed_count'] = len(ready)
    if ready:
        case['second_wait_after_receiver_observed_us'] = stats([row['second_wait_us'] for row in ready])
    case['rank0_core24'] = {key: round(value, 3) if isinstance(value, float) else value
                            for key, value in next(row for row in rows if row['rank'] == 0 and row['core'] == 24).items()}
    cases.append(case)
output = Path('ep32-localdirect-9d830aa/second-route-wait-analysis.json')
output.write_text(json.dumps(cases, indent=2), encoding='utf-8')
report = {'units': 'us', 'cases': cases, 'evidence': str(output.resolve())}
encoded = json.dumps(report, separators=(',', ':'))
assert len(encoded.encode()) <= 3800
print(encoded)
