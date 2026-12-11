"""Inspect existing attempts 13/14 without querying devices, sending probes or changing test files."""
import json
from pathlib import Path
import socket
import time

assert socket.gethostname()=='root-184'
root=Path('/root/ubx-ep16-urma-ccfe74629aad')
def load(path):
    if not path.is_file():return None
    try:return json.loads(path.read_text())
    except (ValueError,OSError):return None
result={'host':'root@90.90.93.184','hostname':socket.gethostname(),'read_only':True,
        'npu_work_launched':False,'device_queries':0,'cases':[],
        'scope':'existing metadata only; intermediate observations do not establish completion or a baseline pass'}
for attempt in (13,14):
    case=root/('bs512-full-rdma31.5-'+str(attempt))
    receipt=load(root/(case.name+'-receipt.json'))
    row={'attempt':attempt,'directory_exists':case.is_dir(),'receipt_exists':receipt is not None,
         'clock_models':len(list((case/'clock-calibration').glob('local*.model'))),
         'worker_logs':len(list(case.glob('rank*/worker.log'))),'last_stage_by_rank':{},'occupancy':{}}
    for rank in range(16):
        path=case/f'rank{rank}/task-launches.jsonl'
        if not path.is_file():continue
        lines=path.read_text(errors='replace').splitlines()
        for line in reversed(lines):
            try:last=json.loads(line)
            except ValueError:continue
            row['last_stage_by_rank'][str(rank)]=last['stage'];break
    snapshots=[entry for rank in range(16) if (entry:=load(case/f'rank{rank}/round0-sync-snapshot.json')) is not None]
    row['captured_ranks']=len(snapshots)
    if snapshots:
        row['output_matches_ranks']=sum(s['output_matches'] for s in snapshots)
        row['max_dispatch_us_observed']=round(max(s['last_core_end']-s['first_core_start'] for s in snapshots)/1000,3)
    for phase in ('initialized','round0_snapshot_captured'):
        record=load(case/('occupancy-'+phase+'.json'))
        if record is not None:row['occupancy'][phase]={key:record[key] for key in ('clean','worker_count','sample_end_epoch_ms')}
    warm=load(case/'path-warmup.json')
    if warm:row['path_warmup']={key:warm.get(key) for key in ('enabled','successful_paths','elapsed_ms','control_delay_ms')}
    if receipt:row['outcome']={key:receipt.get(key) for key in ('diagnostic_only','first_warmup_only','phase','error','cooldown')}
    elif not case.exists():
        reference=root/'bs512-path-control-cleanup.json' if attempt==13 else root/'bs512-full-rdma31.5-13-receipt.json'
        if reference.is_file():row['minimum_cooldown_remaining_seconds']=round(max(0,360-(time.time()-reference.stat().st_mtime)),1)
    result['cases'].append(row)
output=json.dumps(result,separators=(',',':'));assert len(output.encode())<10000
print(output)
