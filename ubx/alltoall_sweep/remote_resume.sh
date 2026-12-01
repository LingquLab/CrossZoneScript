#!/usr/bin/env bash
# Preserve completed cohorts, stop the observed training launcher, then measure the remaining cohorts.
set -eo pipefail
alltoall_root=$1
alltoall_revision=$2
. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh >/dev/null 2>&1
export LD_LIBRARY_PATH=/root/ubx-intra-forward-aebbbdff8495/install/lib:/root/ubx-intra-forward-aebbbdff8495/install/lib64:${LD_LIBRARY_PATH:-}
python3 "$alltoall_root/stop_observed_launcher.py" "$alltoall_root"
python3 "$alltoall_root/remote_cleanup.py" "$alltoall_root" >"$alltoall_root/resume-cleanup.stdout.log" 2>"$alltoall_root/resume-cleanup.stderr.log"
python3 - "$alltoall_root" <<'PY'
import json,subprocess,sys,time
from pathlib import Path
root=Path(sys.argv[1])
p=subprocess.run(['pgrep','-f',str(root/'build/ubx_forward_worker')],capture_output=True,timeout=10)
assert p.returncode==1,'previous benchmark workers still exist'
for world in range(8,17):
    for repeat in (1,2,3):
        partial=root/'results'/('world'+str(world))/('run'+str(repeat))
        if partial.is_dir() and not (partial/'summary.json').is_file():
            target=partial.with_name(partial.name+'.interrupted-'+str(time.time_ns()))
            partial.rename(target)
            print(json.dumps({'archived_interrupted_cohort':str(target)}))
PY
python3 "$alltoall_root/remote_sweep.py" "$alltoall_root" "$alltoall_revision" >"$alltoall_root/resume-sweep.stdout.log" 2>"$alltoall_root/resume-sweep.stderr.log"
python3 - "$alltoall_root" <<'PY'
import json,sys
from pathlib import Path
root=Path(sys.argv[1])
rows=[json.loads(line) for line in (root/'resume-sweep.stdout.log').read_text().splitlines()]
assert len(rows)==27 and sum(r['verified_rank_rounds'] for r in rows)==77760
print(json.dumps({'root':str(root),'results':rows}))
PY
