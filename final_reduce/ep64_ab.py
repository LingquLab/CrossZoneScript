"""Prepare all nodes and run one 64-rank MegaMoE collective from eight concurrent workers."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shlex
import sys
import time
import uuid

from build_on_pod import make_bundle, stage_and_build, in_container
from idle_ab import PROBE, remote_python, SIZES

REVISION = 'c7a1efd70272c934a5f46340795838a165ac5462'

WORKER = r"""
set -eo pipefail
root=$1
cd "$root/src"
test "$(cat "$root/revision.txt")" = "$2"
if [[ -f /opt/deepgemm-ep64/etc/worker-env.sh ]]; then
    source /opt/deepgemm-ep64/etc/worker-env.sh
elif [[ -f /usr/local/Ascend/ascend-toolkit/set_env.sh ]]; then
    source /usr/local/Ascend/ascend-toolkit/set_env.sh
elif [[ -f /usr/local/Ascend/cann/set_env.sh ]]; then
    source /usr/local/Ascend/cann/set_env.sh
fi
export PYTHONPATH="$PWD:${PYTHONPATH:-}" DG_JIT_CACHE_DIR="$root/jit"
export DEEP_GEMM_POD_UNION_URMA_MIN_TOKENS=32 HCCL_NPU_SOCKET_PORT_RANGE=auto
export MASTER_ADDR="$3" MASTER_PORT="$4" RANK="$5" WORLD_SIZE=8
out="$root/$6"
mkdir "$out"
py=$(cat "$root/python.txt")
if ! timeout -k 10 560 "$py" tests/test_mega_moe.py --num-processes 8 --num-tokens 32 64 128 256 512 1024 \
    --hidden 5120 --intermediate-hidden 2304 --num-experts 384 --num-topk 6 --num-shared-experts 1 \
    --activation-clamp 10 --low-latency 1 --clock-align 1 --routing balanced --skip-baseline \
    --pr19-reduce-ab --samples-dir "$out" >"$out/run.log" 2>&1; then
    echo "FAILED node $RANK"
    grep -iE 'RuntimeError|AssertionError|ImportError|error:|ValueError|timeout' "$out/run.log" | cut -c1-300 | tail -5 || true
    exit 0
fi
"$py" - "$out" "$RANK" <<'VALIDATE'
import csv,json,math,sys
from pathlib import Path
root=Path(sys.argv[1])
node=int(sys.argv[2])
results=[]
for idx,bs in enumerate([32,64,128,256,512,1024],1):
    case=root/f'case{idx:03d}_bs{bs}_shared1'
    for rank in range(node*8,node*8+8):
        for policy in ('prefix','sentinel'):
            for metric in ('msprof','call'):
                with (case/policy/f'rank{rank:04d}_{metric}.csv').open() as f:
                    values=[float(row['duration_us']) for row in csv.DictReader(f)]
                assert len(values)==30 and all(math.isfinite(x) and x>0 for x in values)
    if node==0:
        r=json.loads((case/'comparison.json').read_text())
        assert r['ranks']==64 and r['tokens_per_rank']==bs and r['output_bitwise_equal'] and len(r['call_p50_us'])==2
        assert r['backend']==('v5' if bs>=512 else 'v0')
        results.append(r)
print('VERIFIED '+json.dumps(results))
VALIDATE
"""


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    nodes=args['nodes']
    assert len(set(nodes))==len(nodes)==8
    bundle,digest=make_bundle(REVISION)
    run='ep64-'+uuid.uuid4().hex[:12]
    port=40000+int(run[-4:],16)%15000

    def prepare(i):
        cfg=dict(args,nodes=[nodes[i]])
        root=f'/workspace/final-reduce-6989-pr19-node{i}'
        probe='cd '+root+' 2>/dev/null && test "$(cat revision.txt)" = '+REVISION+' && test -s python.txt && compgen -G "src/deep_gemm/_C*.so" >/dev/null && echo READY || echo BUILD'
        if in_container(cfg,probe,timeout=30).strip()!='READY':
            stage_and_build(cfg,bundle,digest,root,REVISION)
        return root

    with ThreadPoolExecutor(8) as pool:
        roots=list(pool.map(prepare,range(8)))
        def check(host):
            return json.loads(remote_python(args,host,"import sys\nsys.argv.append('inventory')\n"+PROBE,45))
        deadline=time.monotonic()+900
        while True:
            rows=list(pool.map(check,nodes))
            if all(r.get('container') and r['cards']==['idle']*8 for r in rows):
                time.sleep(.000005)
                rows=list(pool.map(check,nodes))
                if all(r.get('container') and r['cards']==['idle']*8 for r in rows):
                    break
            if time.monotonic()>=deadline:
                sys.exit('No EP64 launch; occupancy '+json.dumps(rows))
            time.sleep(1)
        def launch(i):
            cmd=['docker','exec','-i','deepep_test','bash','-s','--',roots[i],REVISION,nodes[0],str(port),str(i),run]
            src="""import subprocess
p=subprocess.run(%r,input=%r,capture_output=True,text=True,timeout=590)
print(p.stdout.strip())
if p.returncode: print('WORKER_EXIT',p.returncode,p.stderr[-400:])
""" % (cmd,WORKER)
            try:
                return remote_python(args,nodes[i],src,650)
            except (SystemExit,Exception) as e:
                return 'TRANSPORT '+str(e)[:150]
        reports=list(pool.map(launch,range(8)))
    failed=[(i,r[-650:]) for i,r in enumerate(reports) if not r.startswith('VERIFIED ')]
    if failed:
        sys.exit(run+' '+str(failed)[:2700])
    print('EP64_RESULT',REVISION,run,reports[0].removeprefix('VERIFIED '))

if __name__=='__main__':
    main()
