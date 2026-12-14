"""Collect the requested 64P kernel test with unchanged candidate headers."""
import concurrent.futures
import hashlib
import json
from pathlib import Path
import subprocess
import tarfile
import time
import smoke64_843 as driver
import kernel64_collect_843 as collector

BASE = driver.ROOT
CONTROL = BASE / "kernel64-01-control"
CONTROL.mkdir(exist_ok=True)
assert not any((CONTROL / name).exists() for name in ('launched.json','launch-result.json','result.json')), 'Inspect prior launch before resuming'
driver.ROOT = CONTROL
driver.RUN = driver.REMOTE + "/kernel64-01"
driver.RUNNER = (driver.RUNNER.replace("smoke64-01", "kernel64-01")
                 .replace("192.168.0.50", "7.248.102.57").replace("data0.505", "bond0.700")
                 .replace("49830", "49835").replace("900s", "1500s").replace("/smoke.py", "/benchmark.py"))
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
 scratch=Path('/dev/shm/codex-megamoe-ep64-843-20261214-kernel64-01')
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
PACKAGE = r'''
import hashlib,json,tarfile
from pathlib import Path
r=Path(RUN);receipt=json.loads((r/'node-result.json').read_text());assert receipt['exit_code']==0
files=[]
for rank in range(NODE*8,(NODE+1)*8):
 d=r/'results'/('rank'+str(rank).zfill(4))
 for name in ('metadata.json','correctness.json','clock_alignment.json','clock_validation.json'):
  p=d/name;assert p.is_file();files.append(p)
 assert json.loads((d/'correctness.json').read_text())['status']=='PASS'
 captures=list(d.rglob('kernel_details*.csv'));assert len(captures)==1
 files.extend([captures[0],captures[0].with_name('trace_view.json')])
 for sample in range(3):
  for suffix in ('.json','.csv'):
   p=d/('native-timer-'+str(sample).zfill(2))/('rank'+str(rank).zfill(4)+'_timer'+suffix)
   assert p.is_file();files.append(p)
assert all(p.is_file() and p.stat().st_size<128*1024**2 for p in files)
assert sum(p.stat().st_size for p in files)<512*1024**2
manifest={str(p.relative_to(r/'results')):hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
(r/'evidence-manifest.json').write_text(json.dumps(manifest,indent=2))
archive=r/'evidence.tar.gz'
with tarfile.open(archive,'w:gz') as t:
 for p in files:t.add(p,arcname=str(p.relative_to(r/'results')))
 t.add(r/'evidence-manifest.json',arcname='manifest-node'+str(NODE)+'.json')
print(json.dumps(dict(archive=str(archive),bytes=archive.stat().st_size,sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),files=len(files))))
'''


def collect(node):
    alias = driver.HOSTS[node]
    code = "NODE=" + str(node) + "\n" + driver.bind(PACKAGE)
    info = driver.remote(alias, code, alias + "-package", 120)
    path = CONTROL / (alias + "-evidence.tar.gz")
    with path.open("wb") as out, (CONTROL / (alias + "-download.stderr")).open("wb") as err:
        p = subprocess.run(driver.command(alias, "docker exec deepep_test cat " + info["archive"]),
                           stdout=out, stderr=err, timeout=240)
    assert p.returncode == 0 and path.stat().st_size == info["bytes"]
    assert hashlib.sha256(path.read_bytes()).hexdigest() == info["sha256"]
    results = CONTROL / "results"
    results.mkdir(exist_ok=True)
    with tarfile.open(path) as archive:
        for member in archive:
            name = Path(member.name)
            assert member.isfile() and not name.is_absolute() and ".." not in name.parts
            target = results / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as out:
                __import__("shutil").copyfileobj(archive.extractfile(member), out)
    manifest = json.loads((results / ("manifest-node" + str(node) + ".json")).read_text())
    for name, expected in manifest.items():
        assert hashlib.sha256((results / name).read_bytes()).hexdigest() == expected
    return dict(alias=alias, **info)


def main():
    diagnostic = json.loads((BASE / "clock64-diagnostic-control/result.json").read_text())
    assert diagnostic['calibration_valid_ranks'] == diagnostic['nonzero_cycle_ranks'] == 64
    assert diagnostic['dry_run_ranks'] == 0
    script = Path(__file__).with_name("kernel64_benchmark_843.py").read_text()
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
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        packages=list(pool.map(collect,range(8)))
    results=CONTROL/'results'
    canonical=json.loads((BASE/'candidate-manifest-canonical.json').read_text())
    for rank in range(64):
        meta=json.loads((results/f'rank{rank:04d}/metadata.json').read_text())
        assert meta['revision']==canonical['revision'] and meta['headers']==canonical['headers']
    # The collector uses only standard-library CSV/task records on the green PC.
    import sys
    sys.argv=['collect',str(results)]
    with (CONTROL/'collection.stdout').open('w') as output:
        from contextlib import redirect_stdout
        with redirect_stdout(output):collector.main()
    stats=json.loads((results/'statistics.json').read_text())
    assert stats['status']=='PASS' and stats['ranks']==64
    assert all(detail['pooled_duration_us']['count']==1600 for detail in stats['kernel_details'])
    rank_details=[dict(rank=row['rank'],kernel_details=row['kernel_details']) for row in stats['rank_details']]
    report=dict(status='PASS',revision=driver.REV,ranks=64,submitted_per_rank=30,retained_per_rank=25,
                kernel_details=stats['kernel_details'],rank_statistics=rank_details,evidence_directory=str(results),
                rank0_timer_json=str(results/'rank0000/native-timer-00/rank0000_timer.json'),
                archives=packages,end_to_end_latency=None,npu_workload_started=True)
    (CONTROL/'result.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report))


if __name__=='__main__':main()
