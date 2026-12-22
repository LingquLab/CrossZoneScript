"""Read-only EP32 occupancy and NPU utilization check for workers 0-3."""
import concurrent.futures
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

JOB = '7fbb3c25-9e50-4d3d-bed9-3e20cdfb7923'
NODES = [('10.129.108.192',30062),('10.129.107.164',30106),
         ('10.129.111.95',30107),('10.129.111.111',30108)]

NODE = r'''
import json,os,pathlib,re,subprocess,time
assert os.environ.get('MA_JOB_NAME')=='ma-job-'+JOB
assert os.environ.get('VC_TASK_INDEX')==str(INDEX)
def proc_mem(device):
    p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=8,env=dict(os.environ,LC_ALL='C'))
    pids=sorted({int(x) for x in re.findall(r'Process id\s*:\s*(\d+)',p.stdout,re.I)})
    return p.returncode,pids,p.stderr[:120]
def usage(device):
    p=subprocess.run(['npu-smi','info','-t','usages','-i',str(device)],capture_output=True,text=True,timeout=8,env=dict(os.environ,LC_ALL='C'))
    lines=[x.strip() for x in p.stdout.splitlines() if re.search(r'usage|util|aicore|aiv|cube|memory',x,re.I)]
    vals=[]
    for line in lines:
        vals += [float(x) for x in re.findall(r'(\d+(?:\.\d+)?)\s*%',line)]
    return p.returncode,vals[:12],lines[:8],p.stderr[:120]
def process_info(pid):
    out={'pid':pid}
    try:
        path=pathlib.Path('/proc')/str(pid)
        stat=(path/'stat').read_text().rsplit(')',1)[1].split()
        hz=os.sysconf('SC_CLK_TCK');uptime=float(pathlib.Path('/proc/uptime').read_text().split()[0])
        argv=[x.decode(errors='replace') for x in (path/'cmdline').read_bytes().split(bytes([0])) if x]
        out.update(name=(path/'comm').read_text().strip()[:80],state=stat[0],elapsed_seconds=max(0,int(uptime-int(stat[19])/hz)),argv=argv[:8])
    except (OSError,ValueError,IndexError):out['identity']='not_visible_or_exited'
    return out
rows=[]
for device in range(8):
    pr,pids,perr=proc_mem(device);ur,vals,lines,uerr=usage(device)
    rows.append({'device':device,'proc_query_exit':pr,'pids':pids,'usage_query_exit':ur,
                 'usage_percent_values':vals,'usage_lines':lines,'errors':(perr+' '+uerr).strip()[:160]})
all_pids=sorted({pid for row in rows for pid in row['pids']})
print(json.dumps({'worker':INDEX,'devices':rows,'processes':[process_info(pid) for pid in all_pids],
                  'busy_device_count':sum(bool(r['pids']) for r in rows),
                  'devices_with_nonzero_usage':sum(any(v>0 for v in r['usage_percent_values']) for r in rows)},separators=(',',':')))
'''


def main():
    ssh=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    profile=Path(os.environ.get('USERPROFILE','C:/Users/d00943142'))
    key=next((p for p in [profile/'.ssh/public_huabei3_fp8.pem',profile/'.ssh/public_huabei3_fp8'] if p.is_file()),None)
    assert ssh.is_file() and key is not None
    with tempfile.TemporaryDirectory() as tmp:
        cfg=Path(tmp)/'ssh-config';cfg.write_text('')
        def query(item):
            idx,(ip,port)=item
            code='JOB='+repr(JOB)+'\nINDEX='+str(idx)+'\n'+NODE
            argv=['python3','-'] if idx==0 else [str(ssh),'-T','-F',str(cfg),'-o','BatchMode=yes','-o','IdentitiesOnly=yes',
                  '-o','ConnectTimeout=8','-o','ConnectionAttempts=1','-o','ProxyCommand=none','-o','ProxyJump=none',
                  '-o','StrictHostKeyChecking=accept-new','-i',str(key),'-p',str(port),'root@'+ip,'python3 -']
            try:
                p=subprocess.run(argv,input=code,capture_output=True,text=True,timeout=30)
                rows=[json.loads(x) for x in p.stdout.splitlines() if x.startswith('{')]
                return rows[-1] if p.returncode==0 and rows else {'worker':idx,'error':p.stderr[-240:]}
            except subprocess.TimeoutExpired:return {'worker':idx,'error':'worker query timeout'}
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            rows=list(pool.map(query,enumerate(NODES)))
    print(json.dumps({'job_id':JOB,'workers':rows,'read_only':True},separators=(',',':')))


if __name__=='__main__':main()
