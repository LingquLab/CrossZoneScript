"""Stop the user-authorized terminal shell and launchers parenting the current NPU workload."""
import concurrent.futures
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time


def process(pid):
    base=Path('/proc')/str(pid)
    try:
        fields=(base/'stat').read_text().rpartition(')')[2].split()
        return {'pid':pid,'starttime':fields[19],'comm':(base/'comm').read_text().strip(),'ppid':int(fields[1])}
    except (FileNotFoundError,ProcessLookupError):
        return None


def query(device):
    p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=12)
    assert p.returncode==0,'NPU occupancy query failed'
    return [int(x) for x in re.findall(r'Process id:\s*([0-9]+)',p.stdout)]


with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    occupied=sorted({pid for group in pool.map(query,range(16)) for pid in group})
targets=[{'pid':779361,'starttime':'36016814','comm':'bash'}]
seen={779361}
for pid in occupied:
    child=process(pid)
    parent=process(child['ppid']) if child else None
    if parent and parent['comm']=='pt_elastic' and parent['pid'] not in seen:
        targets.append(parent)
        seen.add(parent['pid'])
result=[]
for target in targets:
    now=process(target['pid'])
    if now and all(now[key]==target[key] for key in ('starttime','comm')):
        try:
            os.kill(target['pid'],signal.SIGTERM)
            result.append({'pid':target['pid'],'action':'sigterm','comm':target['comm']})
        except ProcessLookupError:
            pass
    else:
        result.append({'pid':target['pid'],'action':'already_exited_or_changed'})
time.sleep(3)
for target in targets:
    now=process(target['pid'])
    if now and all(now[key]==target[key] for key in ('starttime','comm')):
        try:
            os.kill(target['pid'],signal.SIGKILL)
            result.append({'pid':target['pid'],'action':'sigkill','comm':target['comm']})
        except ProcessLookupError:
            pass
path=Path(sys.argv[1])/('launcher-cleanup-'+str(time.time_ns())+'.json')
path.write_text(json.dumps(result,indent=2))
print(json.dumps({'launcher_cleanup':result}),flush=True)
