"""Isolate continuous 64P execution without the profiler; no performance claim."""
import concurrent.futures
import json
from pathlib import Path
import subprocess
import time
import smoke64_843 as driver

BASE = driver.ROOT
CONTROL = BASE / "continuous64-01-control"
CONTROL.mkdir(exist_ok=True)
assert not any((CONTROL / name).exists() for name in ('launched.json','launch-result.json','result.json')), 'Inspect prior launch before resuming'
driver.ROOT = CONTROL
driver.RUN = driver.REMOTE + "/continuous64-01"
driver.RUNNER = (driver.RUNNER.replace("smoke64-01", "continuous64-01")
                 .replace("192.168.0.50", "7.248.102.57").replace("data0.505", "bond0.700")
                 .replace("49830", "49836").replace("900s", "1500s").replace("/smoke.py", "/benchmark.py")
                 .replace('DG_JIT_CACHE_DIR="$MEGAMOE_RUN_ROOT/jit"','DG_JIT_CACHE_DIR="$r/kernel64-01/jit"'))
SETUP = r'''
import hashlib,json,shutil,sys
from pathlib import Path
r=Path(REMOTE);ready=json.loads((r/'runtime-ready.json').read_text())
assert ready['revision']==REV and ready['extension_sha256']==EXTENSION_SHA
assert hashlib.sha256(Path(ready['extension']).read_bytes()).hexdigest()==EXTENSION_SHA
run=Path(RUN)
assert not any((run/name).exists() for name in ('started.json','node-result.json','results')), 'Inspect prior run before resuming'
payload=json.load(sys.stdin)
small_disk=shutil.disk_usage(r).free<1024**3
if small_disk:
 assert shutil.disk_usage(r).free>128*1024**2,'Insufficient disk for JIT binaries'
 scratch=Path('/dev/shm/codex-megamoe-ep64-843-20261214-continuous64-01')
 assert shutil.disk_usage(scratch.parent).free>4*1024**3,'Insufficient task scratch capacity'
 assert not scratch.exists(),'Inspect existing task scratch before resuming'
else:
 assert shutil.disk_usage(r).free>250*1024**2,'Insufficient profiler/JIT space'
run.mkdir(exist_ok=True)
for name,body in payload.items():
 assert name in ('benchmark.py','run-node.sh')
 p=run/name
 if p.exists():assert p.read_text()==body,'Prepared script identity mismatch: '+name
 else:p.write_text(body)
manifest=json.loads((r/'runtime/runtime-manifest.json').read_text())
for name,expected in manifest['files'].items():
 assert hashlib.sha256((r/'runtime'/name).read_bytes()).hexdigest()==expected,name
if small_disk:
 scratch.mkdir()
 for name in ('results','tmp','device-logs','device-work','torchrun-logs'):
  target=scratch/name;target.mkdir()
  assert not (run/name).exists()
  (run/name).symlink_to(target,target_is_directory=True)
print(json.dumps(dict(prepared=True,free_bytes=shutil.disk_usage(r).free,
 external_scratch=str(scratch) if small_disk else None,jit_on_disk=True)))
'''




def main():
    diagnostic = json.loads((BASE / "clock64-diagnostic-control/result.json").read_text())
    assert diagnostic['calibration_valid_ranks'] == diagnostic['nonzero_cycle_ranks'] == 64
    assert diagnostic['dry_run_ranks'] == 0
    script = Path(__file__).with_name("continuous64_benchmark_843.py").read_text()
    payload = json.dumps({"benchmark.py": script, "run-node.sh": driver.RUNNER}).encode()
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        setup = list(pool.map(lambda alias: driver.remote(alias, driver.bind(SETUP), alias + "-resume-setup", payload=payload), driver.HOSTS))
    for attempt in range(11):
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            occupancy = list(pool.map(lambda alias: dict(alias=alias, **driver.remote(alias, driver.PROBE, alias + "-occupancy")), driver.HOSTS))
        (CONTROL / "occupancy.json").write_text(json.dumps(occupancy, indent=2))
        if all(row['all_idle'] for row in occupancy):
            break
        assert attempt < 10, "Not all64 devices idle; no kernel test launched"
        time.sleep(60)
    with (CONTROL / "launched.json").open('x') as out:
        json.dump(dict(revision=driver.REV, occupancy=occupancy), out)
    processes = []
    for node, alias in enumerate(driver.HOSTS):
        log = (CONTROL / (alias + "-launcher.log")).open("wb")
        p = subprocess.Popen(driver.command(alias, "docker exec deepep_test bash " + driver.RUN + "/run-node.sh " + str(node)),
                             stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        processes.append((alias,p,log))
    deadline = time.monotonic()+1600
    while any(p.poll() is None for _,p,_ in processes):
        assert time.monotonic()<deadline,"Launcher deadline exceeded; inspect remote state before retry"
        time.sleep(2)
    exits=[dict(alias=alias,exit=p.returncode) for alias,p,_ in processes]
    for _,_,log in processes:log.close()
    (CONTROL/'launch-result.json').write_text(json.dumps(exits,indent=2))
    assert all(row['exit']==0 for row in exits),'64P kernel test failed; inspect logs before repeating'
    read_results = r"""
import json
from pathlib import Path
r=Path(RUN); rows=[]
for rank in range(NODE*8,(NODE+1)*8):
 p=r/'results'/('rank'+str(rank).zfill(4))
 result=json.loads((p/'continuous_completion.json').read_text())
 assert result['status']=='PASS' and result['submitted_calls']==30 and not result['profiler_enabled']
 assert json.loads((p/'correctness.json').read_text())['status']=='PASS'
 assert len(json.loads((p/'clock_validation.json').read_text()))==3
 alignment=json.loads((p/'clock_alignment.json').read_text())
 rows.append(dict(rank=rank,**result,release_skew_cycles=alignment['release_skew_cycles']))
print(json.dumps(dict(ranks=rows)))
"""
    def read_node(node):
        alias=driver.HOSTS[node]
        return dict(alias=alias,**driver.remote(alias,'NODE='+str(node)+'\n'+driver.bind(read_results),alias+'-completion',60))
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        hosts=list(pool.map(read_node,range(8)))
    report=dict(status='PASS',diagnostic_only=True,revision=driver.REV,profiler_enabled=False,
                submitted_per_rank=30,hosts=hosts,performance_measurement=False,npu_workload_started=True)
    (CONTROL/'result.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report))


if __name__=='__main__':main()
