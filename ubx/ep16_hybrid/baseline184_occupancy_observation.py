"""Observe NPU ownership immediately before first dispatch and after its saved snapshots."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import subprocess
import time


def observe_ep16_occupancy(case,phase):
    assert phase in ('initialized','round0_snapshot_captured')
    started=round(time.time()*1000)
    expected_exe='/root/ubx-ep16-task-audit-66f0ddf9bb7c/host-build/ubx_dispatch_hardware_ep16'
    workers={};ranks=set()
    for directory in Path('/proc').iterdir():
        if not directory.name.isdecimal():continue
        try:
            if str((directory/'exe').resolve())!=expected_exe:continue
            args=[part.decode() for part in (directory/'cmdline').read_bytes().split(b'\0') if part]
            if len(args)<7 or not args[6].startswith(str(case)+'/rank'):continue
            rank,device=int(args[1]),int(args[2])
            assert 0<=rank<16 and 0<=device<16 and args[6]==str(case/f'rank{rank}')
            assert rank not in ranks and device not in workers,'duplicate worker identity'
            ranks.add(rank);workers[device]=int(directory.name)
        except (OSError,ValueError):continue
    own_pids=set(workers.values())
    def query(device):
        row={'device':device,'expected_pid':workers.get(device),'pids':[],'valid':False}
        try:
            completed=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],
                                     capture_output=True,text=True,timeout=12)
            pids=sorted({int(pid) for pid in re.findall(r'Process id\s*:\s*(\d+)',completed.stdout,re.I)})
            valid=completed.returncode==0 and bool(re.search(rf'NPU ID\s*:\s*{device}\b',completed.stdout)) and bool(pids or 'No process in device' in completed.stdout)
            row.update(pids=pids,valid=valid,foreign_pids=sorted(set(pids)-own_pids),
                       expected_pid_missing=workers.get(device) not in pids)
        except (OSError,subprocess.TimeoutExpired) as error:
            row['error']=type(error).__name__
        return row
    with ThreadPoolExecutor(max_workers=8) as pool:
        devices=list(pool.map(query,range(16)))
    clean=len(workers)==16 and len(ranks)==16 and all(row['valid'] and not row['foreign_pids'] and not row['expected_pid_missing'] for row in devices)
    result={'phase':phase,'clean':clean,'sample_start_epoch_ms':started,
            'sample_end_epoch_ms':round(time.time()*1000),'worker_count':len(workers),'devices':devices,
            'scope':'occupancy observed at two boundaries; no exclusive hardware reservation established'}
    (case/('occupancy-'+phase+'.json')).write_text(json.dumps(result))
    assert clean,'foreign or unidentified NPU activity at '+phase+'; measurement is invalid'
    return result
