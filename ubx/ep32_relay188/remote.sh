#!/usr/bin/env bash
set -eo pipefail
root=$1
cleanup=$2
shift 2
stage=preflight
trap 'printf "%s\n" "$stage" >"$root/last-stage"' EXIT
. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh >"$root/cann.log" 2>&1
runtime=/root/ubx-firsttwo-8313b9fb95d0/install
test -r "$runtime/include/tilexr_api.h"
export LD_LIBRARY_PATH="$runtime/lib:$runtime/lib64:${LD_LIBRARY_PATH:-}"
if [ "${RELAY_USE_PREPARED_BUILD:-0}" = 1 ]; then
    stage=check-prepared-build
    for bs in "$@"; do
        test -x "$root/build-bs$bs/ubx_ep32_relay_worker"
        test -s "$root/build-bs$bs/ubx_ep32_intra_relay.o"
        results="$root/results-bs$bs"
        if [ -e "$results" ]; then
            test -s "$results/summary.json"
        fi
    done
else
    mkdir "$root/source"
    tar -xzf "$root/source.tar.gz" -C "$root/source"

    for bs in "$@"; do
        build="$root/build-bs$bs"
        stage="configure-bs$bs"
        cmake -S "$root/source/experiments/intra_server_forward" -B "$build" \
            -DCMAKE_BUILD_TYPE=Release -DTILEXR_INSTALL="$runtime" "-DFORWARD_EP32_RELAY_BS=$bs" \
            >"$root/$stage.log" 2>&1
        stage="build-bs$bs"
        cmake --build "$build" --target ubx_ep32_relay_worker -j4 >"$root/$stage.log" 2>&1
    done
fi

stage=occupancy
if [ "$cleanup" = cleanup ]; then
    python3 "$root/remote_cleanup.py" "$root" >"$root/cleanup.log" 2>&1
fi
python3 - "${RELAY_OCCUPANCY_WAIT:-120}" >"$root/occupancy.json" <<'PY'
from concurrent.futures import ThreadPoolExecutor
import json
import re
import subprocess
import sys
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

deadline = time.monotonic() + int(sys.argv[1])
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

for bs in "$@"; do
    stage="measure-bs$bs"
    if [ -s "$root/results-bs$bs/summary.json" ]; then
        continue
    fi
    timeout -k 12s 570s python3 "$root/source/experiments/intra_server_forward/ep32_relay.py" \
        --build "$root/build-bs$bs" --output "$root/results-bs$bs" --bs "$bs" \
        --port "$((29820 + bs / 2))" --tick-hz 1000000000 \
        --warmup 10 --measured 50 --timeout 90 >"$root/$stage.log" 2>&1
done

stage=summarize
python3 - "$root" "$ASCEND_HOME_PATH" "$@" <<'PY'
import json
from pathlib import Path
import sys

root, cann = Path(sys.argv[1]), Path(sys.argv[2])
batches = []
case_keys = ('mode', 'direct_writes', 'first_hop_writes', 'second_hop_writes',
             'rank_rounds', 'payload_checked_rank_rounds')
fields = ('planning_data_prepare_us', 'planning_compute_us', 'planning_us', 'forwarding_us',
          'planning_and_forwarding_us', 'round_us')
modes = ('single-direct', 'ab-local-first-dedup', 'ab-local-first-copy',
         'ab-cross-first-dedup', 'ab-cross-first-copy', 'dual-prefix')
for bs in map(int, sys.argv[3:]):
    results = root / f'results-bs{bs}'
    result = json.loads((results / 'summary.json').read_text())
    assert result['physical_devices'] == list(range(16)) and result['aiv_per_rank'] == 24
    assert result['bs'] == bs and result['tick_hz'] == 1000000000
    assert result['warmup'] == 10 and result['measured'] == 50
    assert tuple(row['mode'] for row in result['cases']) == modes
    assert result['final_writes'] > 0 and not result['rdma_launched'] and not result['hccl_launched']
    assert result['profiling'] == 'tilexr_profiling_records.v1' and not result['clock_synchronization']
    cases = []
    for row in result['cases']:
        assert row['rank_rounds'] == 960 and row['payload_checked_rank_rounds'] == 48
        assert row['direct_writes'] + row['second_hop_writes'] == result['final_writes']
        cases.append({**{key: row[key] for key in case_keys},
                      **{key: [round(row[key][q], 3) for q in ('median', 'p95')] for key in fields}})
    batches.append(dict(bs=bs, results=str(results), final_writes=result['final_writes'], modes=cases,
                        route_sha256=result['route_sha256'], artifacts=result['artifact_sha256']))

cleanup_file = root / 'cleanup-before-run.json'
cleanup = json.loads(cleanup_file.read_text()) if cleanup_file.is_file() else None
print(json.dumps(dict(cleanup=None if cleanup is None else dict(
                          busy_devices=[row['device'] for row in cleanup['before'] if row['pids']],
                          terminated=cleanup['sigterm'], killed=cleanup['sigkill'], all_idle=cleanup['all_idle']),
                      cann=cann.resolve().name, runtime='8313b9fb95d0', root=str(root),
                      measurements=batches, stat_order=['median', 'p95'], aiv=24, warmup=10, measured=50),
                 separators=(',', ':')))
PY
stage=complete
