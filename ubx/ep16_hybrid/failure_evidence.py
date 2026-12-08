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
                excerpts=[re.sub(r'[\x00-\x1f\x7f]', ' ', line)[-240:] for line in chosen])

rows=[]
for bs, percent, mode in cases:
    root=Path('/root/ubx-ep16-hybrid-'+revision[:12]+('-core-total' if mode=='core-total' else ''))
    case=root/f'bs{bs}-{mode}-rdma{percent}-{attempt}'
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
meminfo=dict(line.split(':',1) for line in Path('/proc/meminfo').read_text().splitlines() if ':' in line)
print(json.dumps(dict(revision=revision,attempt=attempt,cases=rows,devices=devices,processes=processes,
                     memory={key:meminfo[key].strip() for key in ('MemTotal','MemAvailable','SwapFree')}),separators=(',',':')))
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
