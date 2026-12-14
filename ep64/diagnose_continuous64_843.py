"""Isolate continuous 64P execution without the profiler; no performance claim."""
import concurrent.futures
import json
from pathlib import Path
import subprocess
import time
import smoke64_843 as driver

BASE = driver.ROOT
CONTROL = BASE / "continuous64-02-control"
CONTROL.mkdir(exist_ok=True)
assert not any((CONTROL / name).exists() for name in ('launched.json','launch-result.json','result.json')), 'Inspect prior launch before resuming'
driver.ROOT = CONTROL
driver.RUN = driver.REMOTE + "/continuous64-02"
driver.RUNNER = (driver.RUNNER.replace("smoke64-01", "continuous64-02")
                 .replace("192.168.0.50", "7.248.102.57").replace("data0.505", "bond0.700")
                 .replace("49830", "49837").replace("900s", "1500s").replace("/smoke.py", "/benchmark.py")
)
SETUP = r'''
import hashlib,json,shutil,sys,os
from pathlib import Path
r=Path(REMOTE);ready=json.loads((r/'runtime-ready.json').read_text())
assert ready['revision']==REV and ready['extension_sha256']==EXTENSION_SHA
assert hashlib.sha256(Path(ready['extension']).read_bytes()).hexdigest()==EXTENSION_SHA
run=Path(RUN)
assert not any((run/name).exists() for name in ('started.json','node-result.json','results')), 'Inspect prior run before resuming'
payload=json.load(sys.stdin)
if run.exists():
 for name,body in payload.items():
  assert name in ('benchmark.py','run-node.sh')
  assert (run/name).is_file() and (run/name).read_text()==body,'Prepared script mismatch: '+name
 manifest=json.loads((r/'runtime/runtime-manifest.json').read_text())
 for name,expected in manifest['files'].items():
  assert hashlib.sha256((r/'runtime'/name).read_bytes()).hexdigest()==expected,name
 cache=r/'kernel64-01/jit'
 assert len(list((run/'jit').rglob('.committed')))>=5
 for source in cache.rglob('*'):
  if source.is_file():assert hashlib.sha256(source.read_bytes()).digest()==hashlib.sha256((run/'jit'/source.relative_to(cache)).read_bytes()).digest(),'Prepared cache mismatch'
 print(json.dumps(dict(prepared=True,reused=True,external_scratch=str(run.resolve()) if run.is_symlink() else None)))
 sys.exit(0)
small_disk=shutil.disk_usage(r).free<1024**3
if small_disk:
 assert not (os.statvfs('/dev/shm').f_flag & os.ST_NOEXEC),'Shared-memory executable mapping unavailable'
 scratch=Path('/dev/shm/codex-megamoe-ep64-843-20261214-continuous64-02')
 assert shutil.disk_usage(scratch.parent).free>4*1024**3,'Insufficient task scratch capacity'
 assert not scratch.exists(),'Inspect existing task scratch before resuming'
else:
 assert shutil.disk_usage(r).free>250*1024**2,'Insufficient profiler/JIT space'
if small_disk:
 scratch.mkdir()
 assert not run.exists() and not run.is_symlink(),'Inspect existing run before relocation'
 run.symlink_to(scratch,target_is_directory=True)
else:run.mkdir(exist_ok=True)
cache=r/'kernel64-01/jit'
assert len(list(cache.rglob('.committed')))>=5,'Expected verified cache missing'
shutil.copytree(cache,run/'jit')
for source in cache.rglob('*'):
 if source.is_file():assert hashlib.sha256(source.read_bytes()).digest()==hashlib.sha256((run/'jit'/source.relative_to(cache)).read_bytes()).digest(),'Cache copy mismatch'
for name,body in payload.items():
 assert name in ('benchmark.py','run-node.sh')
 p=run/name
 if p.exists():assert p.read_text()==body,'Prepared script identity mismatch: '+name
 else:p.write_text(body)
manifest=json.loads((r/'runtime/runtime-manifest.json').read_text())
for name,expected in manifest['files'].items():
 assert hashlib.sha256((r/'runtime'/name).read_bytes()).hexdigest()==expected,name
print(json.dumps(dict(prepared=True,free_bytes=shutil.disk_usage(r).free,
 external_scratch=str(scratch) if small_disk else None,jit_on_disk=not small_disk)))
'''




def main():
    diagnostic = json.loads((BASE / "clock64-diagnostic-control/result.json").read_text())
    assert diagnostic['calibration_valid_ranks'] == diagnostic['nonzero_cycle_ranks'] == 64
    assert diagnostic['dry_run_ranks'] == 0
    script = Path(__file__).with_name("continuous64_benchmark_843.py").read_text()
    payload = json.dumps({"benchmark.py": script, "run-node.sh": driver.RUNNER}).encode()
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda alias: driver.remote(alias, driver.bind(SETUP), alias + "-verified-setup", payload=payload), driver.HOSTS))
    def occupancy_one(alias):
        try:
            return dict(alias=alias, **driver.remote(alias, driver.PROBE, alias + '-occupancy'))
        except (AssertionError, OSError, subprocess.TimeoutExpired) as exc:
            return dict(alias=alias,all_idle=False,state='unknown',probe_error=type(exc).__name__)
    for attempt in range(11):
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            occupancy = list(pool.map(occupancy_one, driver.HOSTS))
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
