"""Read-only bounded occupancy wait for the explicitly requested physical devices 0..15."""
import concurrent.futures
import json
import re
import subprocess
import time


def probe(i):
    p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(i)],capture_output=True,text=True,timeout=12)
    ids=[int(s) for s in re.findall(r'Process id:\s*([0-9]+)',p.stdout)]
    matched=bool(re.search(r'NPU ID\s*:\s*'+str(i)+r'(?:\s|$)',p.stdout))
    return {'device':i,'state':'busy' if ids else 'idle' if p.returncode==0 and matched else 'indeterminate','pids':ids,'exit':p.returncode}


start=time.monotonic()
while True:
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        devices=list(pool.map(probe,range(16)))
    ready=all(d['state']=='idle' for d in devices)
    if ready or time.monotonic()-start>=120:
        break
    time.sleep(5)
print(json.dumps({'all_idle':ready,'wait_seconds':round(time.monotonic()-start,2),'devices':devices}))
