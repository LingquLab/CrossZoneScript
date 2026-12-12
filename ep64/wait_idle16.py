"""Find two completely idle nodes among the user's eight aliases; do not launch a workload."""
import concurrent.futures
import datetime
import json
from pathlib import Path
import shlex
import subprocess
import time
from check_environment import HOSTS, call
PROBE = r'''
import concurrent.futures,json,re,subprocess

def one(device):
    try:
        p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=6)
        recognized=bool(re.search(r'NPU ID\s*:\s*'+str(device)+r'\b',p.stdout))
        busy=bool(re.search(r'Process id\s*:',p.stdout))
        return 'unknown' if p.returncode or not recognized else 'busy' if busy else 'idle'
    except (OSError,subprocess.TimeoutExpired):return 'unknown'
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:devices=list(pool.map(one,range(8)))
print(json.dumps({'devices':devices,'idle':all(x=='idle' for x in devices)}))
'''
def check(alias):
    try:
        row=call(alias,'python3 -c '+shlex.quote(PROBE),20)
        return dict(alias=alias,**row)
    except subprocess.TimeoutExpired:return {'alias':alias,'state':'timeout','exit':-1}

def main():
    deadline=time.monotonic()+125
    polls=0
    while True:
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:hosts=list(pool.map(check,HOSTS))
        polls+=1
        selected=[row['alias'] for row in hosts if row.get('result',{}).get('idle') is True][:2]
        report={'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'polls':polls,'ranks':16,'hosts':hosts,'selected':selected if len(selected)==2 else None,'npu_workload_started':False}
        Path('idle16-evidence.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
        if len(selected)==2 or time.monotonic()>=deadline:
            print(json.dumps(report));return
        time.sleep(5)
if __name__=='__main__':main()
