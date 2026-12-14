"""Run a bounded 64-rank communication smoke test only when all named devices are idle."""
import concurrent.futures
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
import time
from prepare_843 import ROOT, REV, SSH

REMOTE = "/home/codex-megamoe-ep64-843-20261214"
RUN = REMOTE + "/smoke64-01"
EXTENSION_SHA = "3da9b4eecccafc7f27e93af1294d1db5f92c0a6b3ebe1f6baa336edf6b397f46"
HOSTS = ["ep64-" + str(n) for n in range(57, 65)]
SMOKE = '''from datetime import timedelta
import json,os
from pathlib import Path
import torch,torch_npu
import torch.distributed as dist
rank=int(os.environ['RANK']);local=int(os.environ['LOCAL_RANK'])
torch.npu.set_device(local)
dist.init_process_group('hccl',timeout=timedelta(seconds=600),device_id=torch.device(f'npu:{local}'))
assert dist.get_world_size()==64
print(json.dumps(dict(rank=rank,stage='initial_allreduce_begin')),flush=True)
t=torch.ones((1,),dtype=torch.float32,device=f'npu:{local}')
dist.all_reduce(t);torch.npu.synchronize();assert t.item()==64
print(json.dumps(dict(rank=rank,stage='allreduce_pass')),flush=True)
import deep_gemm as dg
native=dg.SymmBuffer(dist.group.WORLD,384,1024,6,5120,2304,num_shared_experts=1)
torch.npu.synchronize();dist.barrier()
print(json.dumps(dict(rank=rank,stage='native_symmbuffer_pass')),flush=True)
from deep_gemm.mega.clock_align import ClockAlign
clock=ClockAlign(dist.group.WORLD,200000)
with clock.launch('64P communication smoke') as (alignment,release):release()
torch.npu.synchronize()
directory=Path(os.environ['MEGAMOE_RUN_ROOT'])/'results';directory.mkdir(exist_ok=True)
(directory/f'rank{rank:04d}.json').write_text(json.dumps(dict(status='PASS',rank=rank,allreduce=64,
 native_symmbuffer=True,clock_alignment=alignment)))
print(json.dumps(dict(rank=rank,stage='clock_sync_pass')),flush=True)
dist.barrier();dist.destroy_process_group()
'''
RUNNER = '''#!/bin/bash
set -euo pipefail
r=/home/codex-megamoe-ep64-843-20261214
export MEGAMOE_RUN_ROOT="$r/smoke64-01"
export ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.3.0
export ASCEND_TOOLKIT_HOME="$ASCEND_HOME_PATH" ASCEND_OPP_PATH="$ASCEND_HOME_PATH/opp" ASCEND_AICPU_PATH="$ASCEND_HOME_PATH"
export PATH="$ASCEND_HOME_PATH/tools/ccec_compiler/bin:$ASCEND_HOME_PATH/bin:/usr/local/python3.12.13/bin:$PATH"
export LD_LIBRARY_PATH="$r/runtime/compiler-runtime:$ASCEND_HOME_PATH/lib64:${LD_LIBRARY_PATH:-}"
export PYTHONPATH="$r/runtime/source:$r/runtime/source/tests:${PYTHONPATH:-}"
export HCCL_SOCKET_IFNAME=data0.505 GLOO_SOCKET_IFNAME=data0.505
export HCCL_HOST_SOCKET_PORT_RANGE=auto HCCL_NPU_SOCKET_PORT_RANGE=auto
export HCCL_CONNECT_TIMEOUT=120 HCCL_EXEC_TIMEOUT=180
export ASCEND_RT_VISIBLE_DEVICES=0,1,2,3,4,5,6,7
export TMPDIR="$MEGAMOE_RUN_ROOT/tmp" DG_JIT_CACHE_DIR="$MEGAMOE_RUN_ROOT/jit"
export ASCEND_PROCESS_LOG_PATH="$MEGAMOE_RUN_ROOT/device-logs" ASCEND_WORK_PATH="$MEGAMOE_RUN_ROOT/device-work"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TASK_QUEUE_ENABLE=0
export ASCEND_GLOBAL_LOG_LEVEL=3 CCC_OVERRIDE_OPTIONS=+-U__cpp_concepts DG_JIT_LAUNCH_TIMEOUT=180
mkdir -p "$TMPDIR" "$DG_JIT_CACHE_DIR" "$ASCEND_PROCESS_LOG_PATH" "$ASCEND_WORK_PATH"
cd "$MEGAMOE_RUN_ROOT"
test ! -e started.json
printf '{"node_rank":%s}\n' "$1" > started.json
set +e
timeout --kill-after=20s 900s /usr/local/python3.12.13/bin/python3 -m torch.distributed.run --nnodes=8 --nproc-per-node=8 --node-rank="$1" --master-addr=192.168.0.50 --master-port=49830 --log-dir="$MEGAMOE_RUN_ROOT/torchrun-logs" --redirects=3 --tee=0 "$MEGAMOE_RUN_ROOT/smoke.py"
rc=$?
printf '{"exit_code":%s}\n' "$rc" > node-result.json
exit "$rc"
'''
PROBE = r'''
import concurrent.futures,json,re,subprocess
def one(d):
 try:
  p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(d)],capture_output=True,text=True,timeout=8)
  valid=p.returncode==0 and re.search(r'NPU ID\s*:\s*'+str(d)+r'\b',p.stdout) is not None
  count=len(re.findall(r'Process id\s*:',p.stdout))
  state='busy' if valid and count else ('idle' if valid and 'No process in device.' in p.stdout else 'unknown')
  return dict(device=d,state=state,process_count=count if valid else None)
 except (OSError,subprocess.TimeoutExpired):return dict(device=d,state='unknown')
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:devices=list(pool.map(one,range(8)))
print(json.dumps(dict(devices=devices,all_idle=all(x['state']=='idle' for x in devices))))
'''


def command(alias, action):
    return [SSH, "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
            "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=6", alias, action]


def remote(alias, code, label, timeout=45, payload=None):
    action = "docker exec " + ("-i " if payload else "") + "deepep_test python3 -c " + shlex.quote(code)
    p = subprocess.run(command(alias, action), input=payload, capture_output=True, timeout=timeout)
    (ROOT / (label + ".stdout")).write_bytes(p.stdout)
    (ROOT / (label + ".stderr")).write_bytes(p.stderr)
    assert p.returncode == 0, "Remote phase failed: " + label
    lines = [line for line in p.stdout.decode("utf-8", errors="replace").splitlines() if line.startswith("{")]
    assert lines
    return json.loads(lines[-1])


SETUP = r'''
import hashlib,json,shutil,sys
from pathlib import Path
r=Path(REMOTE);ready=json.loads((r/'runtime-ready.json').read_text())
assert ready['revision']==REV and ready['extension_sha256']==EXTENSION_SHA
assert hashlib.sha256(Path(ready['extension']).read_bytes()).hexdigest()==EXTENSION_SHA
run=r/'smoke64-01';assert not run.exists(),'Smoke attempt already prepared; inspect saved state'
assert shutil.disk_usage(r).free>100*1024**2
run.mkdir();payload=json.load(sys.stdin)
for name,body in payload.items():
 assert name in ('smoke.py','run-node.sh')
 (run/name).write_text(body)
print(json.dumps(dict(prepared=True,runner_sha256=hashlib.sha256((run/'run-node.sh').read_bytes()).hexdigest())))
'''
COLLECT = r'''
import json
from pathlib import Path
r=Path(RUN);receipt=json.loads((r/'node-result.json').read_text());assert receipt['exit_code']==0
rows=[json.loads(p.read_text()) for p in sorted((r/'results').glob('rank*.json'))]
assert len(rows)==8 and all(x['status']=='PASS' and x['native_symmbuffer'] and x['allreduce']==64 for x in rows)
print(json.dumps(dict(node_exit=0,ranks=[x['rank'] for x in rows],passed_ranks=8,
                     clock_release_skew_cycles=max(x['clock_alignment']['release_skew_cycles'] for x in rows))))
'''


def bind(code):
    return "REMOTE=" + repr(REMOTE) + "\nRUN=" + repr(RUN) + "\nREV=" + repr(REV) + "\nEXTENSION_SHA=" + repr(EXTENSION_SHA) + "\n" + code


def main():
    payload = json.dumps({"smoke.py": SMOKE, "run-node.sh": RUNNER}).encode()
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda alias: remote(alias, bind(SETUP), alias + "-smoke-setup", payload=payload), HOSTS))
    (ROOT / "smoke-env-list.json").write_text(json.dumps(dict(version=1, defaults=dict(devices=list(range(8))),
            environments=[dict(name=alias, host=alias) for alias in HOSTS]), indent=2))
    for attempt in range(11):
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            occupancy = list(pool.map(lambda alias: dict(alias=alias, **remote(alias, PROBE, alias + "-smoke-occupancy")), HOSTS))
        (ROOT / "smoke64-occupancy.json").write_text(json.dumps(occupancy, indent=2))
        if all(row["all_idle"] for row in occupancy):
            break
        if attempt == 10:
            raise RuntimeError("No workload started: not all 64 devices idle after bounded 60-second polling")
        time.sleep(60)
    marker = ROOT / "smoke64-launch.json"
    with marker.open("x") as out:
        json.dump(dict(hosts=HOSTS, revision=REV, occupancy=occupancy), out)
    processes = []
    for node, alias in enumerate(HOSTS):
        log = (ROOT / (alias + "-smoke-launch.log")).open("wb")
        p = subprocess.Popen(command(alias, "docker exec deepep_test bash " + RUN + "/run-node.sh " + str(node)),
                             stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        processes.append((alias, p, log))
    deadline = time.monotonic() + 1000
    while any(p.poll() is None for _, p, _ in processes):
        assert time.monotonic() < deadline, "Foreground launcher deadline exceeded; inspect remote state before retry"
        time.sleep(2)
    exits = [dict(alias=alias, exit=p.returncode) for alias, p, _ in processes]
    for _, _, log in processes:
        log.close()
    (ROOT / "smoke64-launch-result.json").write_text(json.dumps(exits, indent=2))
    assert all(x["exit"] == 0 for x in exits), "64P smoke failed; inspect rank logs without replaying"
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        hosts = list(pool.map(lambda alias: dict(alias=alias, **remote(alias, bind(COLLECT), alias + "-smoke-result")), HOSTS))
    assert sorted(rank for row in hosts for rank in row["ranks"]) == list(range(64))
    report = dict(status="PASS", revision=REV, ranks=64, hosts=hosts,
                  scope="AllReduce, native SymmBuffer and ClockAlign; no MegaMoE performance capture yet", npu_workload_started=True)
    (ROOT / "smoke64-result.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report))


if __name__ == "__main__":
    main()
