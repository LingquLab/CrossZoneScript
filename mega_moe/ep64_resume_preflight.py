#!/usr/bin/env python3
"""Check EP64 availability and prior artifact evidence without launching kernels."""
import json
from pathlib import Path
import ep64_preflight


def main():
    ep64_preflight.main()
    current = Path.cwd()
    prior = current.parent / '5735f1d7-9d92-472d-8f2f-cc5af04b5643' / 'urma-bench'
    revision = '67cab53c20a7e7430ed7249f84b2b65f03b338c7'
    evidence = {}
    for name, path in {
        'build': prior / revision / 'host0-build.stdout.json',
        'launch_ab': prior / 'pod23-dispatch-ub-ab/results.json',
    }.items():
        evidence[name] = {'exists': path.is_file()}
        if path.is_file():
            data = json.loads(path.read_text(encoding='utf-8'))
            if name == 'build':
                evidence[name].update(revision=data['revision'], status=data['status'],
                                     artifact_sha256=data['builds'][0]['artifact_sha256'])
            else:
                evidence[name]['ub128'] = [{key: row[key] for key in
                    ('revision', 'status', 'local_memory_kib', 'kernel_sha256')}
                    for row in data if row.get('local_memory_kib') == 128]
    print(json.dumps({'prior_evidence': evidence}))
    report = json.loads((current / 'urma-bench/ep64-preflight.json').read_text())
    assert report['device_counts'] == {'idle': 64, 'busy': 0, 'indeterminate': 0}
    assert all(row['environment']['cann_9_2_0_present'] and row['environment']['hydra']
               and row['environment']['urma_devices'] > 0 for row in report['hosts'])
    assert all(row['exists'] for row in evidence.values())
    assert evidence['build']['revision'] == revision and evidence['build']['status'] == 'PASS'
    assert len(evidence['launch_ab']['ub128']) == 1
    assert evidence['launch_ab']['ub128'][0]['status'] == 'PASS'


if __name__ == '__main__':
    main()
