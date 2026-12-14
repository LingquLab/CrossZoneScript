"""Record clock-counter and handshake evidence without weakening calibration checks."""
import concurrent.futures
import json
from pathlib import Path
import subprocess
import time
import smoke64_843 as driver

BASE = driver.ROOT
CONTROL = BASE / "clock64-diagnostic-control"
CONTROL.mkdir(exist_ok=False)
driver.ROOT = CONTROL
driver.RUN = driver.REMOTE + "/clock64-diagnostic-01"
driver.SETUP = driver.SETUP.replace("smoke64-01", "clock64-diagnostic-01")
driver.RUNNER = (driver.RUNNER.replace("smoke64-01", "clock64-diagnostic-01")
                 .replace("192.168.0.50", "7.248.102.57").replace("data0.505", "bond0.700")
                 .replace("49830", "49834"))
DIAGNOSTIC = '''from datetime import timedelta
import json,os
from pathlib import Path
import torch,torch_npu
import torch.distributed as dist
rank=int(os.environ['RANK']);local=int(os.environ['LOCAL_RANK'])
torch.npu.set_device(local)
dist.init_process_group('hccl',timeout=timedelta(seconds=600),device_id=torch.device(f'npu:{local}'))
assert dist.get_world_size()==64
directory=Path(os.environ['MEGAMOE_RUN_ROOT'])/'results';directory.mkdir(exist_ok=True)
t=torch.ones((1,),device='npu');dist.all_reduce(t);torch.npu.synchronize();assert t.item()==64
import deep_gemm as dg
from deep_gemm.mega.clock_align import ClockAlign,estimate_offset
native=dg.SymmBuffer(dist.group.WORLD,384,1024,6,5120,2304,num_shared_experts=1)
torch.npu.synchronize();dist.barrier()
clock=ClockAlign(dist.group.WORLD,200000)
dry_run=bool(dg._C.get_dry_run())
dg._C._clock_align_sleep_until(0,clock.release)
standalone=clock.release.cpu().tolist()
clock.mailboxes.buffer.zero_();clock.samples.zero_()
torch.npu.current_stream().synchronize();dist.barrier()
dg._C._clock_align_sample(clock.mailboxes,rank,clock.samples)
raw=clock.samples.cpu().tolist()
model=estimate_offset(raw)
mailboxes=clock.mailboxes.buffer.view(torch.int64).reshape(64,-1).cpu().tolist()
valid=[]
for row in raw:
 a,b,c,d=row
 valid.append(min(row)>0 and d>=a and c>=b and (d-a)-(c-b)>=0)
mailbox_summary=dict(ready_nonzero=sum(row[0]!=0 for row in mailboxes),request_nonzero=sum(row[1]!=0 for row in mailboxes),
 received_nonzero=sum(row[2]!=0 for row in mailboxes),replied_nonzero=sum(row[3]!=0 for row in mailboxes),
 ready_max=max(row[0] for row in mailboxes),local_ready=mailboxes[rank][0],local_request_nonzero=mailboxes[rank][1]!=0,
 local_received_nonzero=mailboxes[rank][2]!=0,local_replied_nonzero=mailboxes[rank][3]!=0)
report=dict(status='MEASURED',rank=rank,allreduce_pass=True,native_symmbuffer_pass=True,dry_run=dry_run,
 standalone_cycles=standalone,cycle_counter_nonzero=min(standalone)>0,cycle_counter_monotonic=standalone[1]>=standalone[0],
 sample_rows=len(raw),nonzero_rows=sum(min(row)>0 for row in raw),valid_rows=sum(valid),
 last_row_nonzero=bool(raw) and min(raw[-1])>0,calibration_model_valid=model is not None,
 model=model,mailbox_summary=mailbox_summary,first_row=raw[0],last_row=raw[-1])
(directory/f'rank{rank:04d}-raw.json').write_text(json.dumps(dict(samples=raw,mailboxes=mailboxes)))
(directory/f'rank{rank:04d}.json').write_text(json.dumps(report))
dist.barrier();dist.destroy_process_group()
'''
COLLECT = r'''
import json
from pathlib import Path
r=Path(RUN);receipt=json.loads((r/'node-result.json').read_text());assert receipt['exit_code']==0
rows=[json.loads((r/'results'/('rank'+str(rank).zfill(4)+'.json')).read_text()) for rank in range(NODE*8,(NODE+1)*8)]
assert all(row['status']=='MEASURED' for row in rows)
print(json.dumps(dict(rows=rows)))
'''


def main():
    compile(DIAGNOSTIC, "diagnostic.py", "exec")
    payload = json.dumps({"smoke.py": DIAGNOSTIC, "run-node.sh": driver.RUNNER}).encode()
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda alias: driver.remote(alias, driver.bind(driver.SETUP), alias + "-setup", payload=payload), driver.HOSTS))
    for attempt in range(11):
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            occupancy = list(pool.map(lambda alias: dict(alias=alias, **driver.remote(alias, driver.PROBE, alias + "-occupancy")), driver.HOSTS))
        (CONTROL / "occupancy.json").write_text(json.dumps(occupancy, indent=2))
        if all(row["all_idle"] for row in occupancy):
            break
        assert attempt < 10, "No NPU workload started: not all64 devices idle after bounded polling"
        time.sleep(60)
    with (CONTROL / "launched.json").open("x") as out:
        json.dump(dict(occupancy=occupancy), out)
    processes = []
    for node, alias in enumerate(driver.HOSTS):
        log = (CONTROL / (alias + "-launcher.log")).open("wb")
        p = subprocess.Popen(driver.command(alias, "docker exec deepep_test bash " + driver.RUN + "/run-node.sh " + str(node)),
                             stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        processes.append((alias, p, log))
    deadline = time.monotonic() + 1000
    while any(p.poll() is None for _, p, _ in processes):
        assert time.monotonic() < deadline, "Launcher deadline exceeded; inspect effects before retry"
        time.sleep(2)
    exits = [dict(alias=alias, exit=p.returncode) for alias, p, _ in processes]
    for _, _, log in processes:
        log.close()
    (CONTROL / "launch-result.json").write_text(json.dumps(exits, indent=2))
    assert all(row["exit"] == 0 for row in exits), "Clock evidence collection failed; inspect rank logs"

    def collect(node):
        code = "NODE=" + str(node) + "\n" + driver.bind(COLLECT)
        return driver.remote(driver.HOSTS[node], code, driver.HOSTS[node] + "-result")["rows"]

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        groups = list(pool.map(collect, range(8)))
    rows = [row for group in groups for row in group]
    assert sorted(row["rank"] for row in rows) == list(range(64))
    report = dict(status="EVIDENCE_COLLECTED", ranks=64, calibration_valid_ranks=sum(row["calibration_model_valid"] for row in rows),
                  nonzero_cycle_ranks=sum(row["cycle_counter_nonzero"] for row in rows),
                  dry_run_ranks=sum(row["dry_run"] for row in rows), rank_details=rows,
                  tests_repeated="only isolated clock diagnostic", npu_workload_started=True, megamoe_performance_run=False)
    (CONTROL / "result.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report))


if __name__ == "__main__":
    main()
