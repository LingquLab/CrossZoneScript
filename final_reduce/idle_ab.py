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
import concurrent.futures, json, os, re, subprocess, sys
def state(i):
    try:
        p = subprocess.run(['/usr/local/sbin/npu-smi','info','-t','proc-mem','-i',str(i)],
                           capture_output=True,text=True,timeout=10,env=dict(os.environ,LC_ALL='C'))
    except (OSError, subprocess.TimeoutExpired) as e:
        return type(e).__name__
    if p.returncode:
        return 'exit_'+str(p.returncode)
    if re.search(r'(?i)process id\s*:',p.stdout):
        return 'busy'
    ids=re.findall(r'(?im)^\s*NPU ID\s*:\s*(\d+)',p.stdout)
    if ids and set(ids)!={str(i)}:
        return 'wrong_id'
    if ids or re.fullmatch(r'\s*No process in device\.?\s*',p.stdout,re.I):
        return 'idle'
    # Preserve the field names only for unrecognized output, never process records.
    fields=re.findall(r'(?m)^\s*([A-Za-z][A-Za-z ()_-]{1,32})\s*:',p.stdout)
    return 'unknown_'+','.join(fields[:3]) if fields else 'unknown_format'
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    states=list(pool.map(state,range(8)))
container = subprocess.run(['docker','inspect','-f','{{.State.Running}}','deepep_test'],
                           capture_output=True,text=True,timeout=8)
running=container.returncode==0 and container.stdout.strip()=='true'
if len(sys.argv)>1:
    print(json.dumps(dict(cards=states,container=running)))
else:
    print('IDLE8' if states==['idle']*8 and running else 'UNAVAILABLE')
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
    docker=shlex.join(['docker','exec','deepep_test','bash','-lc',RUN,'run',REV])
    # Use precisely the same host-side Python probe for selection and final admission.
    gate = ('exec 9>/tmp/final-reduce-6989-ab.lock; flock -n 9 || { echo LOCK_BUSY; exit 0; }; '
            'for i in {1..7}; do row=$('+CHECK+' inventory); '
            'if ! python3 -c '+shlex.quote("import json,sys; r=json.loads(sys.argv[1]); sys.exit(0 if r['container'] and r['cards']==['idle']*8 else 1)")+
            ' "$row"; then echo "GATE_BUSY $row"; exit 0; fi; '
            'if test "$i" -lt 7; then sleep 10; fi; done; '+docker)
    artifact = ('cd /workspace/final-reduce-6989 && test "$(cat revision.txt)" = '+REV+
                ' && test -s python.txt && test -x "$(cat python.txt)" && test -s import.log'
                ' && compgen -G "src/deep_gemm/_C*.so" >/dev/null && echo READY || echo NEED_BUILD')
    inventory={}
    deadline=time.monotonic()+900
    while time.monotonic()<deadline:
        for host in args['nodes']:
            try:
                row=json.loads(run_jump(args,ssh(host,CHECK+' inventory'),timeout=40))
            except (SystemExit, ValueError, TimeoutError) as e:
                row={'probe_error':str(e)[:110]}
            inventory[host]=row
            if row.get('cards')!=['idle']*8 or not row.get('container'):
                continue
            ready=run_jump(args,ssh(host,shlex.join(['docker','exec','deepep_test','bash','-lc',artifact])),timeout=30)
            if ready.strip()!='READY':
                build(dict(args,nodes=[host]))
            report=run_jump(args,ssh(host,shlex.join(['bash','-c',gate])),timeout=800).strip()
            if report.startswith(('GATE_BUSY','LOCK_BUSY')):
                inventory[host]={'last_gate':report[:400]}
                continue
            if 'AB_RESULT ' not in report:
                sys.exit('node '+host+' '+report[-1600:])
            print('node',host,report,flush=True)
            return
        time.sleep(10)
    sys.exit('Idle window expired before launch. '+json.dumps(inventory,separators=(',',':')))


if __name__=='__main__':
    main()
