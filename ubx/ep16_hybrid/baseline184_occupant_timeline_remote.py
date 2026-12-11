"""Read only selected process identities and case 11 timestamps; send no signals or network probes."""
import json
import os
from pathlib import Path
import re
import socket
import time

assert socket.gethostname()=='root-184'
root=Path('/root/ubx-ep16-urma-ccfe74629aad');case=root/'bs512-full-rdma31.5-11'
boot=int(re.search(r'^btime\s+(\d+)$',Path('/proc/stat').read_text(),re.M)[1])
tick_hz=os.sysconf('SC_CLK_TCK')
result={'hostname':socket.gethostname(),'host':'root@90.90.93.184','read_only':True,
        'npu_work_launched':False,'signals_sent':0,'processes':[],
        'process_epoch_scope':'estimated from kernel boot epoch and process start ticks; about one second precision'}
events=[]
for rank in range(16):
    for line in (case/f'rank{rank}/task-launches.jsonl').read_text().splitlines():
        row=json.loads(line)
        if row['stage'] in ('dispatch','warmup_sync_end','round0_snapshot_end'):
            events.append(row)
timeline={}
for stage in ('dispatch','warmup_sync_end','round0_snapshot_end'):
    times=[row['host_ms'] for row in events if row['stage']==stage]
    timeline[stage+'_host_ms_range']=[min(times),max(times)] if times else None
result['case11_timeline']=timeline
cutoff=max(row['host_ms'] for row in events if row['stage']=='round0_snapshot_end')
identities={900607:('batch_send_recv','8036944'),900609:('batch_send_recv','8036944'),
            900605:('hydra_pmi_proxy','8036944'),900603:('mpirun','8036944'),
            900602:('sh','8036944'),855029:('python','7958182')}
for pid,(expected_name,expected_start) in identities.items():
    directory=Path('/proc')/str(pid);row={'pid':pid}
    try:
        stat=(directory/'stat').read_text();name=stat.split(' (',1)[1].rsplit(') ',1)[0]
        parts=stat.rsplit(') ',1)[1].split()
        row.update(name=name,state=parts[0],ppid=int(parts[1]),start_ticks=parts[19],
                   identity_matches=name==expected_name and parts[19]==expected_start)
        start_ms=round((boot+int(parts[19])/tick_hz)*1000)
        row.update(estimated_start_epoch_ms=start_ms,
                   estimated_start_minus_last_snapshot_ms=start_ms-cutoff,
                   clearly_started_after_case11_snapshot=start_ms>cutoff+1000,
                   estimated_age_seconds=round(time.time()-start_ms/1000,1))
        if row['identity_matches']:
            row['executable']=str((directory/'exe').resolve())
            row['cwd']=str((directory/'cwd').resolve())
            command=[part.decode(errors='replace') for part in (directory/'cmdline').read_bytes().split(b'\0') if part]
            row['command_basename']=Path(command[0]).name if command else None
            row['script_basenames']=[Path(arg).name for arg in command[1:] if arg.endswith(('.py','.sh'))][:3]
            markers=('/root/ubx-ep16-task-audit-66f0ddf9bb7c',str(case),str(root/'bs512-full-rdma31.5-12'))
            row['matches_current_ep16_path']=any(marker in text for marker in markers
                                                for text in (row['executable'],row['cwd'],*command))
    except (OSError,ValueError,IndexError,RuntimeError) as exc:
        row['read_error']=type(exc).__name__
    result['processes'].append(row)
output=json.dumps(result,separators=(',',':'));assert len(output.encode())<12000
(root/'bs512-path-control-occupant-timeline.json').write_text(output)
print(output)
