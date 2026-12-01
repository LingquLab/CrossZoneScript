#!/usr/bin/env bash
# Compile the candidate benchmark, clean authorized NPU occupants, and run all P/repeat cohorts.
set -eo pipefail
alltoall_root=$1
alltoall_revision=$2
mkdir -p "$alltoall_root/source"
tar -xzf "$alltoall_root/source.tar.gz" -C "$alltoall_root/source"
. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh >/dev/null 2>&1
cmake -S "$alltoall_root/source/experiments/intra_server_forward" -B "$alltoall_root/build" \
    -DCMAKE_BUILD_TYPE=Release -DTILEXR_INSTALL=/root/ubx-intra-forward-aebbbdff8495/install \
    >"$alltoall_root/configure.log" 2>&1
cmake --build "$alltoall_root/build" -j4 >"$alltoall_root/build.log" 2>&1
export LD_LIBRARY_PATH=/root/ubx-intra-forward-aebbbdff8495/install/lib:/root/ubx-intra-forward-aebbbdff8495/install/lib64:${LD_LIBRARY_PATH:-}
python3 "$alltoall_root/remote_cleanup.py" "$alltoall_root" >"$alltoall_root/cleanup.stdout.log" 2>"$alltoall_root/cleanup.stderr.log"
python3 "$alltoall_root/remote_sweep.py" "$alltoall_root" "$alltoall_revision" >"$alltoall_root/sweep.stdout.log" 2>"$alltoall_root/sweep.stderr.log"
python3 - "$alltoall_root" <<'PY'
import json,sys
from pathlib import Path
root=Path(sys.argv[1])
cleanup=json.loads((root/'cleanup-before-run.json').read_text())
rows=[json.loads(line) for line in (root/'sweep.stdout.log').read_text().splitlines()]
assert len(rows)==27 and sum(r['verified_rank_rounds'] for r in rows)==77760
print(json.dumps({'root':str(root),'cleanup':{'sigterm':cleanup['sigterm'],'sigkill':cleanup['sigkill'],'all_idle':cleanup['all_idle']},'results':rows}))
PY
