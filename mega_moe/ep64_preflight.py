#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""检查 EP64 的八台 Pod 是否具备 64 张空闲卡和 Hydra 启动环境。"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import logging
import sys

from pod_common import connect, credentials
from pod_other_pair_read import OLD
from pod_pair36_read import ROOT, remote_json, scan_devices


def probe(index):
    report = {'host_index': index}
    try:
        with connect(index) as client:
            report['ssh'] = 'authenticated'
            report['environment'] = remote_json(client, '''import json,os,pathlib,shutil
paths = [pathlib.Path('/home/anaconda3/bin')/name for name in ('mpiexec','hydra_pmi_proxy')]
root = pathlib.Path('/usr/local/Ascend/cann-9.2.0')
print(json.dumps({'cann_9_2_0_present':root.is_dir(),'environment_loaded':bool(os.environ.get('ASCEND_HOME_PATH')),
    'hydra':all(os.access(path,os.X_OK) for path in paths),'npu_smi':bool(shutil.which('npu-smi')),
    'urma_devices':len(list(pathlib.Path('/dev').glob('uburma*')))}))
''')
            rows = scan_devices(client, range(8), stop_at_idle=False)
            assert [row['device'] for row in rows] == list(range(8))
            report['device_state'] = {str(row['device']): row['state'] for row in rows}
    except Exception as exc:
        report['error_type'] = type(exc).__name__
    return report


def main():
    logging.disable(logging.CRITICAL)
    sys.path.insert(0, str(OLD / 'ssh-deps'))
    ROOT.mkdir(parents=True, exist_ok=True)
    hosts, _, _ = credentials()
    assert len(hosts) == len(set(hosts)) == 8
    with ThreadPoolExecutor(max_workers=8) as pool:
        reports = list(pool.map(probe, range(8)))
    counts = {state: 0 for state in ('idle', 'busy', 'indeterminate')}
    for report in reports:
        states = report.get('device_state', {}).values()
        counts['indeterminate'] += 8 - len(states)
        for state in states:
            counts[state] += 1
    data = {'checked_at_utc': datetime.now(timezone.utc).isoformat(timespec='seconds'),
            'device_counts': counts, 'hosts': reports}
    (ROOT.parent / 'ep64-preflight.json').write_text(json.dumps(data), encoding='utf-8')
    print(json.dumps(data))


if __name__ == '__main__':
    main()
