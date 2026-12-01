#!/usr/bin/env bash
# Compile the physical-device selector, then measure the eight odd physical cards.
set -eo pipefail
odd_root=$1
odd_revision=$2
mkdir -p "$odd_root/source"
tar -xzf "$odd_root/source.tar.gz" -C "$odd_root/source"
. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh >/dev/null 2>&1
cmake -S "$odd_root/source/experiments/intra_server_forward" -B "$odd_root/build" \
    -DCMAKE_BUILD_TYPE=Release -DTILEXR_INSTALL=/root/ubx-intra-forward-aebbbdff8495/install >"$odd_root/configure.log" 2>&1
cmake --build "$odd_root/build" -j4 >"$odd_root/build.log" 2>&1
export LD_LIBRARY_PATH=/root/ubx-intra-forward-aebbbdff8495/install/lib:/root/ubx-intra-forward-aebbbdff8495/install/lib64:${LD_LIBRARY_PATH:-}
python3 "$odd_root/remote_cleanup.py" "$odd_root" >"$odd_root/cleanup.stdout.log" 2>"$odd_root/cleanup.stderr.log"
python3 "$odd_root/remote_odd.py" "$odd_root" "$odd_revision" >"$odd_root/odd.stdout.log" 2>"$odd_root/odd.stderr.log"
python3 - "$odd_root" <<'PY'
import json,sys
from pathlib import Path
root=Path(sys.argv[1])
rows=[json.loads(line) for line in (root/'odd.stdout.log').read_text().splitlines()]
assert len(rows)==3 and sum(r['verified_rank_rounds'] for r in rows)==5760
med=[];p95=[]
for repeat in (1,2,3):
 out=root/'results/world8'/('run'+str(repeat))
 s=json.loads((out/'summary.json').read_text());v=json.loads((out/'provenance.json').read_text())
 assert s['physical_devices']==list(range(1,16,2)) and v['clock_synchronization'] is False
 for rank in range(8):
  raw=[json.loads(line) for line in (out/('rank'+str(rank)+'.jsonl')).read_text().splitlines()]
  assert len(raw)==240 and all(r['verified'] is True and r['device']==2*rank+1 for r in raw)
 med.append([round(c['slowest_rank_receive_us']['median'],4) for c in s['cases']])
 p95.append([round(c['slowest_rank_receive_us']['p95'],4) for c in s['cases']])
print(json.dumps({'root':str(root),'physical_devices':s['physical_devices'],'median_us':med,'p95_us':p95,
                  'hashes':v['hashes'],'verified_rank_rounds':5760,'clock_synchronization':False},separators=(',',':')))
PY
