#!/usr/bin/env bash
set -eo pipefail
root=$1
stage=preflight
trap 'printf "%s\n" "$stage" >"$root/last-stage"' EXIT
. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh >"$root/cann.log" 2>&1
runtime=/root/ubx-firsttwo-8313b9fb95d0/install
test -r "$runtime/include/tilexr_api.h"
export LD_LIBRARY_PATH="$runtime/lib:$runtime/lib64:${LD_LIBRARY_PATH:-}"
mkdir "$root/source"
tar -xzf "$root/source.tar.gz" -C "$root/source"

stage=configure
cmake -S "$root/source/experiments/intra_server_forward" -B "$root/build"     -DCMAKE_BUILD_TYPE=Release -DTILEXR_INSTALL="$runtime" >"$root/configure.log" 2>&1
stage=build
cmake --build "$root/build" --target ubx_ep32_relay_worker -j4 >"$root/build.log" 2>&1

stage=occupancy
if [ "${2:-}" = cleanup ]; then
    python3 "$root/remote_cleanup.py" "$root" >"$root/cleanup.log" 2>&1
fi
python3 - >"$root/occupancy.json" <<'PY'
from concurrent.futures import ThreadPoolExecutor
import json
import re
import subprocess
import time

def probe(device):
    try:
        result = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)],
                                capture_output=True, text=True, timeout=8)
    except subprocess.TimeoutExpired:
        return device, 'unknown'
    if result.returncode != 0 or not re.search(r'NPU ID\s*:\s*' + str(device) + r'\b', result.stdout):
        return device, 'unknown'
    if re.search(r'Process id\s*:\s*\d+', result.stdout):
        return device, 'busy'
    return device, 'idle' if 'No process in device.' in result.stdout else 'unknown'

deadline = time.monotonic() + 120
with ThreadPoolExecutor(max_workers=16) as pool:
    while True:
        devices = dict(pool.map(probe, range(16)))
        if all(value == 'idle' for value in devices.values()) or time.monotonic() >= deadline:
            break
        time.sleep(5)
print(json.dumps(devices))
if any(value != 'idle' for value in devices.values()):
    raise SystemExit(1)
PY

stage=measure
timeout -k 12s 570s python3 "$root/source/experiments/intra_server_forward/ep32_relay.py"     --build "$root/build" --output "$root/results" --port 29820 --tick-hz 1000000000     --warmup 10 --measured 50 --timeout 90 >"$root/run.log" 2>&1

stage=summarize
python3 - "$root" "$ASCEND_HOME_PATH" <<'PY'
import json
from pathlib import Path
import sys

root, cann = Path(sys.argv[1]), Path(sys.argv[2])
result = json.loads((root / 'results/summary.json').read_text())
assert result['physical_devices'] == list(range(16)) and result['aiv_per_rank'] == 24
assert result['bs'] == 32 and result['tick_hz'] == 1000000000
assert result['warmup'] == 10 and result['measured'] == 50 and len(result['cases']) == 6
assert result['final_writes'] == 2110 and not result['rdma_launched'] and not result['hccl_launched']
assert not result['clock_synchronization']
case_keys = ('mode', 'direct_writes', 'first_hop_writes', 'second_hop_writes',
             'rank_rounds', 'payload_checked_rank_rounds')
fields = ('route_read_us', 'route_compute_us', 'planning_us', 'forwarding_us',
          'planning_and_forwarding_us', 'round_us')
cases = []
for row in result['cases']:
    assert row['rank_rounds'] == 960 and row['payload_checked_rank_rounds'] == 48
    assert row['direct_writes'] + row['second_hop_writes'] == result['final_writes']
    cases.append({**{key: row[key] for key in case_keys},
                  **{key: [round(row[key][q], 3) for q in ('median', 'p95')] for key in fields}})
cleanup_file = root / 'cleanup-before-run.json'
cleanup = json.loads(cleanup_file.read_text()) if cleanup_file.is_file() else None
print(json.dumps(dict(cleanup=None if cleanup is None else dict(
                          busy_devices=[row['device'] for row in cleanup['before'] if row['pids']],
                          terminated=cleanup['sigterm'], killed=cleanup['sigkill'], all_idle=cleanup['all_idle']),
                      cann=cann.resolve().name, runtime='8313b9fb95d0', root=str(root),
                      results=str(root / 'results'), stat_order=['median', 'p95'],
                      modes=cases, aiv=24, warmup=10, measured=50,
                      route_sha256=result['route_sha256'], artifacts=result['artifact_sha256']),
                 separators=(',', ':')))
PY
stage=complete
