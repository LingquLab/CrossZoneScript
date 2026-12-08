"""Read bounded EP16 failure excerpts and current occupancy without starting or stopping workloads."""
import argparse
import json
from pathlib import Path
import re

from run import ssh

REMOTE = r'''
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import subprocess
import sys
import datetime

revision, attempt, cases = sys.argv[1], int(sys.argv[2]), json.loads(sys.argv[3])
pattern = re.compile(r'error|fail|timeout|terminate|killed|abort|exception|507\d+|out of memory', re.I)

def snippets(path):
    if not path.is_file():
        return dict(exists=False)
    with path.open('rb') as stream:
        stream.seek(max(0, path.stat().st_size-24000))
        body=stream.read(24000).decode(errors='replace')
    lines=body.splitlines()
    matched=[line for line in lines if pattern.search(line)]
    chosen=matched[-4:] if matched else lines[-2:]
    return dict(exists=True, bytes=path.stat().st_size,
                modified_utc=datetime.datetime.fromtimestamp(path.stat().st_mtime,datetime.timezone.utc).isoformat(),
                excerpts=[re.sub(r'[\x00-\x1f\x7f]', ' ', line)[-240:] for line in chosen])

rows=[]
evidence_times=[]
for bs, percent, mode in cases:
    root=Path('/root/ubx-ep16-hybrid-'+revision[:12]+('-core-total' if mode=='core-total' else ''))
    case=root/f'bs{bs}-{mode}-rdma{percent}-{attempt}'
    related=list(case.glob('rank*/worker.log'))+list(case.glob('clock-calibration/*.log'))
    related.append(root/(case.name+'-controller.log'))
    evidence_times.extend(path.stat().st_mtime for path in related if path.is_file())
    clocks={}
    for device in (0,1,15):
        clocks[str(device)]=snippets(case/f'clock-calibration/local{device}.log')
    workers={str(rank):snippets(case/f'rank{rank}/worker.log') for rank in (0,1,15)}
    rows.append(dict(bs=bs,percent=percent,profile_mode=mode,
                     controller=snippets(root/(case.name+'-controller.log')),
                     workers=workers,calibration=clocks))

def occupancy(device):
    try:
        result=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],
                              capture_output=True,text=True,timeout=12)
        pids=sorted({int(pid) for pid in re.findall(r'Process id\s*:\s*(\d+)',result.stdout,re.I)})
        known=(result.returncode==0 and re.search(rf'NPU ID\s*:\s*{device}\b',result.stdout)
               and (pids or 'No process in device' in result.stdout))
        return dict(device=device,state=('busy' if pids else 'idle') if known else 'indeterminate',pids=pids)
    except subprocess.TimeoutExpired:
        return dict(device=device,state='indeterminate',timeout=True,pids=[])
with ThreadPoolExecutor(max_workers=8) as pool:
    devices=list(pool.map(occupancy,range(16)))
processes=[]
for pid in sorted({pid for device in devices for pid in device['pids']}):
    stat=Path('/proc')/str(pid)/'status'
    if not stat.is_file():
        continue
    fields={key:value.strip() for key,value in (line.split(':',1) for line in stat.read_text().splitlines() if ':' in line)}
    processes.append(dict(pid=pid, name=fields.get('Name'), state=fields.get('State'),rss=fields.get('VmRSS')))
# Current cgroup counters are supporting evidence only; their historical totals are not attributed to this run.
cgroups=[]
for line in Path('/proc/self/cgroup').read_text().splitlines():
    hierarchy,controllers,relative=line.split(':',2)
    if hierarchy=='0' and not controllers:
        base=Path('/sys/fs/cgroup')
    elif 'memory' in controllers.split(','):
        base=Path('/sys/fs/cgroup/memory')
    else:
        continue
    target=base/relative.lstrip('/')
    if not target.is_dir():
        target=base
    for directory in [target,*target.parents]:
        if directory!=base and base not in directory.parents:
            break
        files={}
        for name in ('memory.events','memory.events.local','memory.current','memory.peak','memory.max',
                     'memory.high','memory.oom.group','memory.limit_in_bytes','memory.usage_in_bytes',
                     'memory.max_usage_in_bytes','memory.failcnt','memory.oom_control'):
            path=directory/name
            if path.is_file():
                value=path.read_text().strip()
                if len(value)<=1500 and re.fullmatch(r'[a-zA-Z0-9_ \n]+',value):
                    files[name]=value
        if files:
            cgroups.append(dict(path=str(directory),values=files))
        if directory==base or len(cgroups)>=8:
            break

kernel_evidence={}
if evidence_times:
    first,last=min(evidence_times)-180,max(evidence_times)+30
    argv=['journalctl','-k','--since','@'+str(int(first)),'--until','@'+str(int(last)),
          '-n','400','--no-pager','-o','short-unix']
    try:
        proc=subprocess.run(argv,capture_output=True,text=True,timeout=20)
        matches=[line for line in proc.stdout.splitlines() if re.search(
            r'oom|out of memory|killed process|ubx_dispatch|ubx_clock|memory cgroup',line,re.I)]
        kernel_evidence=dict(exit=proc.returncode,window_start=first,window_end=last,
                             matching_lines=len(matches),excerpts=[line[-400:] for line in matches[-12:]])
    except (OSError,subprocess.TimeoutExpired) as error:
        kernel_evidence=dict(unavailable=type(error).__name__)
    # A host without retained journald kernel entries may still have the same bounded dmesg window.
    if not kernel_evidence.get('matching_lines'):
        stamp=lambda value:datetime.datetime.fromtimestamp(value).astimezone().strftime('%Y-%m-%d %H:%M:%S')
        try:
            proc=subprocess.run(['dmesg','--since',stamp(first),'--until',stamp(last),'--time-format','iso'],
                                capture_output=True,text=True,timeout=20)
            matches=[line for line in proc.stdout.splitlines() if re.search(
                r'oom|out of memory|killed process|ubx_dispatch|ubx_clock|memory cgroup',line,re.I)]
            kernel_evidence['dmesg']=dict(exit=proc.returncode,matching_lines=len(matches),
                                          excerpts=[line[-400:] for line in matches[-12:]])
        except (OSError,subprocess.TimeoutExpired) as error:
            kernel_evidence['dmesg']=dict(unavailable=type(error).__name__)
meminfo=dict(line.split(':',1) for line in Path('/proc/meminfo').read_text().splitlines() if ':' in line)
print(json.dumps(dict(revision=revision,attempt=attempt,cases=rows,devices=devices,processes=processes,
                     memory={key:meminfo[key].strip() for key in ('MemTotal','MemAvailable','SwapFree')},
                     cgroup_current=cgroups,kernel_evidence=kernel_evidence),separators=(',',':')))
'''


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    revision,attempt,cases=args['revision'],args['attempt'],args['cases']
    assert re.fullmatch('[a-f0-9]{40}',revision)
    assert type(attempt) is int and 1<=attempt<=99
    assert 1<=len(cases)<=6
    for bs,percent,mode in cases:
        assert bs in (32,64,128,256,512) and type(bs) is int
        assert type(percent) in (int,float) and 0<=percent<=50
        assert mode in ('full','core-total')
    result=ssh(['python3','-',revision,str(attempt),json.dumps(cases,separators=(',',':'))],
               'failure-evidence.log',timeout=75,data=REMOTE.encode())
    assert result.returncode==0, 'read-only failure evidence SSH failed'
    report=json.loads(result.stdout)
    assert report['revision']==revision and report['attempt']==attempt
    print(json.dumps(report,separators=(',',':')))


if __name__=='__main__':
    main()
