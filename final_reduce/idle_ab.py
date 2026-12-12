"""Run the two LL policies on an idle eight-device node in the supplied pod."""
import argparse
import json
from pathlib import Path
import shlex
import sys
import time

from build_on_pod import build, REV
from pod_probe import run_jump


PROBE = r"""
import concurrent.futures, re, subprocess
def idle(i):
    try:
        p = subprocess.run(['timeout','8','npu-smi','info','-t','proc-mem','-i',str(i)],
                           capture_output=True,text=True,timeout=12)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return p.returncode == 0 and not p.stderr.strip() and bool(re.search(
        rf'(?im)^\s*NPU ID\s*:\s*{i}\s*$', p.stdout)) and not re.search(
        r'(?i)process id\s*:',p.stdout) and 'No process in device' in p.stdout
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    ready = list(pool.map(idle,range(8)))
container = subprocess.run(['docker','inspect','-f','{{.State.Running}}','deepep_test'],
                           capture_output=True,text=True,timeout=8)
print('IDLE8' if all(ready) and container.stdout.strip()=='true' else 'UNAVAILABLE')
"""
CHECK = shlex.join(['python3','-c',PROBE])
RUN = r"""
set -eo pipefail
root=/workspace/final-reduce-6989
cd "$root/src"
test "$(cat "$root/revision.txt")" = "$1"
if [[ -f /opt/deepgemm-ep64/etc/worker-env.sh ]]; then
    source /opt/deepgemm-ep64/etc/worker-env.sh
elif [[ -f /usr/local/Ascend/ascend-toolkit/set_env.sh ]]; then
    source /usr/local/Ascend/ascend-toolkit/set_env.sh
elif [[ -f /usr/local/Ascend/cann/set_env.sh ]]; then
    source /usr/local/Ascend/cann/set_env.sh
fi
py=$(cat "$root/python.txt")
out=$(mktemp -d "$root/ep8-ab-XXXXXXXX")
export PYTHONPATH="$PWD:${PYTHONPATH:-}" WORLD_SIZE=1 RANK=0 MASTER_ADDR=127.0.0.1
export MASTER_PORT=$("$py" -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
export DG_JIT_CACHE_DIR="$root/jit"
if ! timeout -k 10 540 "$py" tests/test_mega_moe.py --num-processes 8 --num-tokens 32 256 \
        --num-experts 384 --num-topk 6 --num-shared-experts 1 --hidden 5120 --intermediate-hidden 2304 \
        --clock-align 0 --routing balanced --skip-baseline --final-reduce-ab --samples-dir "$out" >"$out/run.log" 2>&1; then
    echo "AB_FAILED $out"
    grep -iE 'error:|Exception|timeout|Error\(|Traceback|AssertionError' "$out/run.log" | cut -c1-280 | tail -6 || true
    exit 0
fi
"$py" - "$out" <<'PYRESULT'
from pathlib import Path
import csv,json,math,sys
out=Path(sys.argv[1])
rows=[]
for case in sorted(out.glob('*/comparison.json')):
    r=json.loads(case.read_text())
    assert r['output_bitwise_equal'] and r['ranks']==8 and r['samples']==30
    for policy in ('token_ready','all_ready'):
        assert r['p50_us'][policy]>0 and math.isfinite(r['p50_us'][policy])
        for i in range(8):
            with (case.parent/policy/f'rank{i:04d}_msprof.csv').open() as f:
                durations=[float(x['duration_us']) for x in csv.DictReader(f)]
            assert len(durations)==30 and all(math.isfinite(x) and x>0 for x in durations)
    rows.append(r)
assert sorted(r['tokens_per_rank'] for r in rows)==[32,256]
print('AB_RESULT '+json.dumps(rows))
PYRESULT
"""


def ssh(host, command):
    return shlex.join(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8',
                       '-o','StrictHostKeyChecking=accept-new','root@'+host,command])


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--args-file',required=True)
    args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
    node=None
    for host in args['nodes']:
        try:
            state=run_jump(args,ssh(host,CHECK),timeout=40).strip()
        except SystemExit:
            continue
        if state=='IDLE8':
            node=host
            break
    if node is None:
        sys.exit('No confirmed idle EP8 node with the test container.')
    print('selected',node,flush=True)
    build(dict(args,nodes=[node]))
    docker=shlex.join(['docker','exec','deepep_test','bash','-lc',RUN,'run',REV])
    # Hold a task lock through the final host-side occupancy checks and the foreground run.
    gate = ('exec 9>/tmp/final-reduce-6989-ab.lock; flock -n 9 || { echo LOCK_BUSY; exit 0; }; '
            'for i in {1..7}; do test "$('+CHECK+')" = IDLE8 || { echo GATE_BUSY; exit 0; }; '
            'if test "$i" -lt 7; then sleep 10; fi; done; '+docker)
    report=run_jump(args,ssh(node,shlex.join(['bash','-c',gate])),timeout=740)
    if 'AB_RESULT ' not in report:
        sys.exit('node '+node+' '+report[-1600:])
    print('node',node,report.strip(),flush=True)


if __name__=='__main__':
    main()
