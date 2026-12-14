"""Isolate continuous 64P execution without the profiler; no performance claim."""
from collections import Counter
import concurrent.futures
import json
from pathlib import Path
import subprocess
import time
import smoke64_843 as driver

ORIGINAL_REMOTE = driver.REMOTE
driver.REV = "2e45e89d12df2f4ef4c07df59685f4e587f90cbc"
driver.REMOTE = "/dev/shm/codex-megamoe-ep64-prefix-store-clean-2e45e89-20261214"
BASE = driver.ROOT
CONTROL = BASE / "store64-01-control"
CONTROL.mkdir(exist_ok=True)
assert not any((CONTROL / name).exists() for name in ('launched.json','launch-result.json','result.json')), 'Inspect prior launch before resuming'
driver.ROOT = CONTROL
driver.RUN = driver.REMOTE + "/store64-01"
driver.RUNNER = (driver.RUNNER.replace(ORIGINAL_REMOTE, driver.REMOTE).replace("smoke64-01", "store64-01")
                 .replace("192.168.0.50", "7.248.102.57").replace("data0.505", "bond0.700")
                 .replace("49830", "49847").replace("900s", "1500s").replace("/smoke.py", "/benchmark.py")
)
SETUP = "\nimport hashlib,json,os,shutil,sys\nfrom pathlib import Path\nold=Path('/home/codex-megamoe-ep64-843-20261214')\nr=Path(REMOTE);run=Path(RUN);payload=json.load(sys.stdin)\nheader_name='source/deep_gemm/include/deep_gemm/mega_moe.hpp'\nassert set(payload)=={'benchmark.py','run-node.sh','candidate_header'}\nassert hashlib.sha256(payload['candidate_header'].encode()).hexdigest()=='eb6b1179e78e0a1c60c1d75aba0e48a2271014807f44289e18560f84800217e7'\nassert not any((run/name).exists() for name in ('started.json','node-result.json','results')),'Inspect existing launch before resume'\nassert not (os.statvfs('/dev/shm').f_flag & os.ST_NOEXEC)\nif not (r/'runtime-ready.json').exists():\n assert shutil.disk_usage('/dev/shm').free>512*1024**2\n original=json.loads((old/'runtime/runtime-manifest.json').read_text())\n assert original['revision']=='8437522b3f29e1883c97861ee0c14990bb8da20a'\n assert header_name in original['files']\n for name,expected in original['files'].items():\n  assert hashlib.sha256((old/'runtime'/name).read_bytes()).hexdigest()==expected,name\n r.mkdir(exist_ok=True)\n assert not (r/'runtime').exists(),'Inspect interrupted variant runtime copy'\n shutil.copytree(old/'runtime',r/'runtime')\n header=r/'runtime'/header_name\n header.write_bytes(payload['candidate_header'].encode())\n original['files'][header_name]='eb6b1179e78e0a1c60c1d75aba0e48a2271014807f44289e18560f84800217e7'\n original['revision']=REV\n original['host_extension_revision']='8437522b3f29e1883c97861ee0c14990bb8da20a'\n original['headers']={str(p.relative_to(r/'runtime/source')):hashlib.sha256(p.read_bytes()).hexdigest() for p in (r/'runtime/source/deep_gemm/include').rglob('*.hpp')}\n assert len(original['headers'])==49\n (r/'runtime/runtime-manifest.json').write_text(json.dumps(original,indent=2))\n ext=next((r/'runtime/source/deep_gemm').glob('_C.cpython-312*.so'))\n assert hashlib.sha256(ext.read_bytes()).hexdigest()==EXTENSION_SHA\n (r/'runtime-ready.json').write_text(json.dumps(dict(revision=REV,host_extension_revision=original['host_extension_revision'],extension_sha256=EXTENSION_SHA,extension=str(ext))))\nready=json.loads((r/'runtime-ready.json').read_text());assert ready['revision']==REV and ready['extension_sha256']==EXTENSION_SHA\nmanifest=json.loads((r/'runtime/runtime-manifest.json').read_text())\nfor name,expected in manifest['files'].items():assert hashlib.sha256((r/'runtime'/name).read_bytes()).hexdigest()==expected,name\nrun.mkdir(exist_ok=True)\nfor name in ('benchmark.py','run-node.sh'):\n p=run/name\n if p.exists():assert p.read_text()==payload[name],'Prepared script mismatch: '+name\n else:p.write_text(payload[name])\n# Fresh cache is necessary: the candidate changes a device header only.\ncache=run/'jit';cache.mkdir(exist_ok=True);assert not any(cache.iterdir()),'Inspect prior JIT work before replay'\nprint(json.dumps(dict(prepared=True,revision=REV,host_extension_revision=ready['host_extension_revision'],fresh_jit=True,header_sha256='eb6b1179e78e0a1c60c1d75aba0e48a2271014807f44289e18560f84800217e7')))\n"




def main():
    diagnostic = json.loads((BASE / "clock64-diagnostic-control/result.json").read_text())
    assert diagnostic['calibration_valid_ranks'] == diagnostic['nonzero_cycle_ranks'] == 64
    assert diagnostic['dry_run_ranks'] == 0
    script = Path(__file__).with_name("store64_benchmark_843.py").read_text()
    import sys
    header=Path(sys.argv[1]).read_bytes().decode()
    payload = json.dumps({"benchmark.py": script, "run-node.sh": driver.RUNNER,"candidate_header":header}).encode()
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
    snapshot_read = r"""
import json
from pathlib import Path
r=Path(RUN);rows=[]
for rank in range(NODE*8,(NODE+1)*8):
 d=r/'results'/('rank'+str(rank).zfill(4));p=d/'packet_snapshot.json'
 if p.exists():rows.append(json.loads(p.read_text()))
 else:rows.append(dict(rank=rank,error=(d/'packet_snapshot_error.json').read_text() if (d/'packet_snapshot_error.json').exists() else 'No snapshot'))
print(json.dumps(dict(snapshots=rows)))
"""
    def snapshots(node):
        alias=driver.HOSTS[node]
        return driver.remote(alias,'NODE='+str(node)+'\n'+driver.bind(snapshot_read),alias+'-snapshot',120)['snapshots']
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        all_snapshots=[row for group in pool.map(snapshots,range(8)) for row in group]
    expected={};received={};snapshot_errors=[];component_errors=[]
    expected_rows={rank:Counter() for rank in range(64)};received_rows={}
    for row in all_snapshots:
        if 'error' in row:
            snapshot_errors.append(dict(rank=row['rank'],error=row['error']));continue
        component_errors.extend(dict(rank=row['rank'],**detail) for detail in row.get('component_errors',[]))
        for peer,digest in row['routed_expected']:expected_rows[peer][digest]+=1
        received_rows[row['rank']]=Counter(row['routed_received'])
        for packet in row['expected']:
            key=(packet['source'],packet['destination'],packet['expert'],packet['chunk'])
            assert key not in expected,'Duplicate expected packet'
            expected[key]=packet
        for packet in row['received']:
            key=(packet['source'],packet['destination'],packet['expected_expert'],0)
            assert key not in received,'Duplicate received packet'
            received[key]=packet
    mismatches=[]
    for key in sorted(expected.keys() | received.keys()):
        exp=expected.get(key);got=received.get(key)
        fields=['missing'] if exp is None or got is None else [name for name in ('expert','chunk','rows','epoch','prefix','x_sha','sf_sha') if exp[name]!=got[name]]
        if fields:mismatches.append(dict(key=key,fields=fields,expected=exp,received=got))
    routed_mismatches=[]
    for rank in range(64):
        wanted=expected_rows[rank];actual=received_rows.get(rank,Counter())
        missing=wanted-actual;unexpected=actual-wanted
        if sum(wanted.values())!=6144 or sum(actual.values())!=6144 or missing or unexpected:
            routed_mismatches.append(dict(rank=rank,expected_rows=sum(wanted.values()),received_rows=sum(actual.values()),
                missing_rows=sum(missing.values()),unexpected_rows=sum(unexpected.values()),
                examples_missing=list(missing.items())[:4],examples_unexpected=list(unexpected.items())[:4]))
    packet_report=dict(status='FAIL' if snapshot_errors or mismatches or routed_mismatches else 'PASS',
        expected_packets=len(expected),received_packets=len(received),snapshot_errors=snapshot_errors,
        mismatch_count=len(mismatches),examples=mismatches[:20],routed_input_mismatches=routed_mismatches,component_errors=component_errors,after_kernel_completion=True)
    (CONTROL/'packet_snapshot_comparison.json').write_text(json.dumps(packet_report,indent=2))
    assert all(row['exit']==0 for row in exits), '64P numerical/continuous diagnostic failed; postcompletion packet mismatches='+str(len(mismatches))+'; routed input ranks='+str(len(routed_mismatches))+'; snapshot errors='+str(len(snapshot_errors))+'; read saved evidence'
    assert packet_report['status']=='PASS','Packet integrity failed; inspect saved comparison'

    read_results = r"""
import json
from pathlib import Path
r=Path(RUN); rows=[]
for rank in range(NODE*8,(NODE+1)*8):
 p=r/'results'/('rank'+str(rank).zfill(4))
 prefill=json.loads((p/'inbox_prefill.json').read_text());assert prefill['payload_byte']==165 and prefill['commit_byte']==0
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
    report=dict(status='PASS',diagnostic_only=True,revision=driver.REV,experimental_prefix_store_clean=True,inbox_payload_prefill=0xA5,profiler_enabled=False,
                submitted_per_rank=30,hosts=hosts,performance_measurement=False,npu_workload_started=True)
    (CONTROL/'result.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report))


if __name__=='__main__':main()
