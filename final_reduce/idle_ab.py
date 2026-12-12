"""Run the two LL policies on an idle eight-device node in the supplied pod."""
import argparse
import json
from pathlib import Path
import shlex
import sys
import time
import tempfile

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
if ! timeout -k 10 540 "$py" tests/test_mega_moe.py --num-processes 8 --num-tokens "${@:2}" \
        --num-experts 384 --num-topk 6 --num-shared-experts 1 --hidden 5120 --intermediate-hidden 2304 \
        --clock-align 0 --routing balanced --skip-baseline --final-reduce-ab --samples-dir "$out" >"$out/run.log" 2>&1; then
    echo "AB_FAILED $out"
    grep -iE 'error:|Exception|timeout|Error\(|Traceback|AssertionError' "$out/run.log" | cut -c1-280 | tail -6 || true
    exit 0
fi
"$py" - "$out" "${@:2}" <<'PYRESULT'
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
assert sorted(r['tokens_per_rank'] for r in rows)==sorted(map(int,sys.argv[2:]))
print('AB_RESULT '+json.dumps(rows))
PYRESULT
"""


def ssh(host, command):
    return shlex.join(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8',
                       '-o','StrictHostKeyChecking=accept-new','root@'+host,command])


SIZES = [32, 64, 128, 256, 512, 1024]
AUDIT = r"""
import json, math, os, sys
from pathlib import Path
root=Path('/workspace/final-reduce-6989')
active=0
for proc in Path('/proc').glob('[0-9]*'):
    try:
        if str((proc/'cwd').resolve()).startswith(str(root)+'/') and 'test_mega_moe.py' in (proc/'cmdline').read_bytes().decode(errors='replace'):
            active+=1
    except (OSError, RuntimeError):
        continue
runs=list(root.glob('ep8-ab-*'))
results={}
for run in runs:
    for f in run.glob('*/comparison.json'):
        import csv
        r=json.loads(f.read_text())
        assert r['output_bitwise_equal'] and r['samples']==30 and r['ranks']==8
        for policy in ('token_ready','all_ready'):
            assert r['p50_us'][policy]>0 and math.isfinite(r['p50_us'][policy])
            for rank in range(8):
                with (f.parent/policy/f'rank{rank:04d}_msprof.csv').open() as stream:
                    values=[float(x['duration_us']) for x in csv.DictReader(stream)]
                assert len(values)==30 and all(math.isfinite(x) and x>0 for x in values)
        results[r['tokens_per_rank']]=r
print(json.dumps(dict(active=active,runs=len(runs),results=list(results.values()))))
"""


def remote_python(args, host, source, timeout):
    with tempfile.TemporaryFile() as stream:
        stream.write(source.encode())
        stream.seek(0)
        return run_jump(args,ssh(host,'python3 -'),input_file=stream,timeout=timeout).strip()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    inventory={}
    prior={}
    for host in args['nodes']:
        # Read only the task's running container. A stopped container cannot own active workers.
        source="""import subprocess, json
c=subprocess.run(['docker','inspect','-f','{{.State.Running}}','deepep_test'],capture_output=True,text=True)
if c.stdout.strip()!='true':
    print(json.dumps({'active':0,'runs':0,'results':[]}))
else:
    p=subprocess.run(['docker','exec','-i','deepep_test','python3','-'],input=%r,text=True,capture_output=True,timeout=30)
    print(p.stdout.strip() if p.returncode==0 else json.dumps({'audit_error':p.stderr[-250:]}))
""" % AUDIT
        row=json.loads(remote_python(args,host,source,50))
        if row.get('audit_error') or row['active']:
            sys.exit('Previous run audit '+host+' '+str(row)[:500])
        prior[host]=row
    print('prior runs', {k:v['runs'] for k,v in prior.items()},flush=True)
    hosts=sorted(args['nodes'],key=lambda h:-len(prior[h]['results']))
    deadline=time.monotonic()+900
    while time.monotonic()<deadline:
        for host in hosts:
            done={r['tokens_per_rank']:r for r in prior[host]['results']}
            pending=[bs for bs in SIZES if bs not in done]
            if pending:
                row=json.loads(remote_python(args,host,"import sys\nsys.argv.append('inventory')\n"+PROBE,45))
                inventory[host]=row
                if row.get('cards')!=['idle']*8 or not row.get('container'):
                    continue
                ready=remote_python(args,host,"""import subprocess
p=subprocess.run(['docker','exec','deepep_test','bash','-c',%r],capture_output=True)
print('READY' if p.returncode==0 else 'NEED_BUILD')
""" % ('cd /workspace/final-reduce-6989 && test "$(cat revision.txt)" = '+REV+
       ' && test -s python.txt && test -x "$(cat python.txt)" && compgen -G "src/deep_gemm/_C*.so" >/dev/null'),40)
                if ready!='READY':
                    build(dict(args,nodes=[host]))
                # The earlier selection query and this fresh query bracket at least 5 us.
                controller="""import fcntl, json, subprocess, sys, time
lock=open('/tmp/final-reduce-6989-ab.lock','a')
try:
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
except BlockingIOError:
    print('LOCK_BUSY'); sys.exit(0)
time.sleep(0.000005)
q=subprocess.run(['python3','-','inventory'],input=%r,text=True,capture_output=True,timeout=25)
if q.returncode:
    print('PROBE_FAILED'); sys.exit(0)
r=json.loads(q.stdout)
if not r['container'] or r['cards']!=['idle']*8:
    print('GATE_BUSY '+q.stdout.strip()); sys.exit(0)
p=subprocess.run(['docker','exec','-i','deepep_test','bash','-s','--',%r]+%r,input=%r,text=True,capture_output=True,timeout=640)
print(p.stdout.strip())
if p.returncode: print('RUNNER_ERROR '+str(p.returncode)+' '+p.stderr[-500:])
""" % (PROBE,REV,list(map(str,pending)),RUN)
                report=remote_python(args,host,controller,690)
                if report.startswith(('GATE_BUSY','LOCK_BUSY')):
                    inventory[host]=report[:400]
                    continue
                if 'AB_RESULT ' not in report:
                    sys.exit(host+' '+report[-1500:])
                new=json.loads(report.split('AB_RESULT ',1)[1])
                done.update((v['tokens_per_rank'],v) for v in new)
            assert all(bs in done for bs in SIZES)
            print('AB_RESULT',host,json.dumps([done[bs] for bs in SIZES]),flush=True)
            return
        time.sleep(1)
    sys.exit('Idle window ended '+json.dumps(inventory,separators=(',',':')))


if __name__=='__main__':
    main()
