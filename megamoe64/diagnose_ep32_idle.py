"""Read saved idle gate evidence and identify current NPU process names without modifying workloads."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

REMOTE = r'''
import concurrent.futures,collections,json,os,pathlib,subprocess
JOB='7fbb3c25-9e50-4d3d-bed9-3e20cdfb7923'
assert os.environ.get('MA_JOB_NAME')=='ma-job-'+JOB
assert os.environ.get('VC_TASK_INDEX')=='0'
case=pathlib.Path('/mnt/sfsturbo/tilexr/workspaces/hapi-dhp/runs/clock-ep64-profile-51211142/case-ep32-bs1024-l6-f1-opt23-profile1-i1')
receipt=json.loads((case/'execution.json').read_text())
assert receipt['status']=='BLOCKED' and receipt['npu_started'] is False
polls=json.loads((case/'preflight-occupancy.json').read_text())
nodes=[('10.129.108.192',30062),('10.129.107.164',30106),
       ('10.129.111.95',30107),('10.129.111.111',30108)]
historical=[]
all_idle_samples=0
longest_all_idle=0.0
idle_begin=None
for poll in polls:
    confirmed=len(poll['nodes'])==4 and all(n.get('idle') for n in poll['nodes'])
    if confirmed:
        all_idle_samples+=1
        if idle_begin is None:idle_begin=poll['monotonic']
        longest_all_idle=max(longest_all_idle,poll['monotonic']-idle_begin)
    else:idle_begin=None
for idx in range(4):
    records=[node for poll in polls for node in poll['nodes'] if node['worker']==idx]
    counts=collections.Counter(device['state'] for row in records for device in row.get('devices',[]))
    latest=records[-1] if records else {}
    historical.append({'worker':idx,'polls':len(records),'states':dict(counts),
                       'errors':sum('error' in row for row in records),
                       'latest_busy_devices':[d['device'] for d in latest.get('devices',[]) if d['state']=='busy'],
                       'latest_unknown_devices':[d['device'] for d in latest.get('devices',[]) if d['state']=='indeterminate']})
NODE=r"""
import concurrent.futures,json,os,pathlib,sys
assert os.environ.get('MA_JOB_NAME')=='ma-job-'+JOB
assert os.environ.get('VC_TASK_INDEX')==str(INDEX)
src=pathlib.Path('/mnt/sfsturbo/tilexr/workspaces/hapi-dhp/runs/clock-ep64-profile-51211142/source-r5/DeepGEMM-Ascend')
sys.path.insert(0,str(src/'tests/megamoe_pooled'))
from combine_occupancy import probe_device
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    devices=list(pool.map(probe_device,range(8)))
pids=sorted({pid for device in devices for pid in device['pids']})
processes=[]
uptime=float(pathlib.Path('/proc/uptime').read_text().split()[0]);hz=os.sysconf('SC_CLK_TCK')
for pid in pids[:16]:
    row={'pid':pid}
    try:
        path=pathlib.Path('/proc')/str(pid)
        stat=(path/'stat').read_text().rsplit(')',1)[1].split()
        row.update(name=(path/'comm').read_text().strip()[:64],state=stat[0],
                   elapsed_seconds=max(0,int(uptime-int(stat[19])/hz)))
        parent=pathlib.Path('/proc')/stat[1]/'comm'
        if parent.is_file():row['parent_name']=parent.read_text().strip()[:64]
        argv=[v.decode(errors='replace') for v in (path/'cmdline').read_bytes().split(bytes([0])) if v]
        if argv:row['executable']=argv[0][:240]
        scripts=[pathlib.Path(v).name for v in argv[1:] if v.endswith(('.py','.sh'))]
        if scripts:row['script_names']=scripts[:2]
        allowed={'--nnodes','--node-rank','--tokens','--local-experts','--shared','--binary','--profile','--gmm-opt','--master-port','--domain'}
        row['test_options']={v:argv[i+1][:240] for i,v in enumerate(argv[:-1]) if v in allowed}
        run_ids=[v.split(b'=',1)[1].decode(errors='replace')[:180] for v in (path/'environ').read_bytes().split(bytes([0])) if v.startswith(b'TILEXR_TEST_RUN_ID=')]
        row['run_id']=run_ids[0] if run_ids else None
    except (OSError,ValueError,IndexError):row['identity']='not_visible_or_exited'
    processes.append(row)
print(json.dumps({'worker':INDEX,'idle_devices':[d['device'] for d in devices if d['state']=='idle'],
      'busy_devices':[d['device'] for d in devices if d['state']=='busy'],
      'unknown_devices':[d['device'] for d in devices if d['state']=='indeterminate'],
      'processes':processes},separators=(',',':')))
"""
def probe(idx):
    ip,port=nodes[idx]
    code='JOB='+repr(JOB)+'\nINDEX='+str(idx)+'\n'+NODE
    argv=['python3','-'] if idx==0 else ['ssh','-T','-F','/dev/null','-o','BatchMode=yes',
          '-o','ConnectTimeout=8','-o','ConnectionAttempts=1','-o','StrictHostKeyChecking=accept-new',
          '-p',str(port),'root@'+ip,'python3 -']
    try:
        p=subprocess.run(argv,input=code,capture_output=True,text=True,timeout=25)
        rows=[json.loads(line) for line in p.stdout.splitlines() if line.startswith('{')]
        return rows[-1] if p.returncode==0 and rows else {'worker':idx,'error':'Read-only query failed','exit_code':p.returncode}
    except subprocess.TimeoutExpired:return {'worker':idx,'error':'Read-only query deadline'}
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    probes=list(pool.map(probe,range(4)))
print(json.dumps({'job_id':JOB,'previous_status':receipt['status'],'tests_started':False,
      'polls':len(polls),'observation_span_seconds':round(polls[-1]['monotonic']-polls[0]['monotonic'],2) if polls else 0,
      'all32_idle_samples':all_idle_samples,'longest_confirmed_all_idle_seconds':round(longest_all_idle,3),
      'historical':historical,'current_all_device_occupancy':probes},separators=(',',':')))
'''


def main():
    ssh=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    profile=Path(os.environ.get('USERPROFILE','C:/Users/d00943142'))
    key=next((p for p in [profile/'.ssh/public_huabei3_fp8.pem',profile/'.ssh/public_huabei3_fp8'] if p.is_file()),None)
    assert ssh.is_file() and key is not None
    with tempfile.TemporaryDirectory() as tmp:
        config=Path(tmp)/'ssh-config';config.write_text('')
        argv=[str(ssh),'-T','-F',str(config),'-o','BatchMode=yes','-o','IdentitiesOnly=yes',
              '-o','ConnectTimeout=10','-o','ConnectionAttempts=1','-o','ProxyCommand=none',
              '-o','ProxyJump=none','-o','StrictHostKeyChecking=accept-new','-i',str(key),'-p','31811',
              'root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com','python3 -']
        p=subprocess.run(argv,input=REMOTE,capture_output=True,text=True,timeout=75)
    Path('idle-diagnosis.stdout').write_text(p.stdout,encoding='utf-8')
    Path('idle-diagnosis.stderr').write_text(p.stderr,encoding='utf-8')
    rows=[json.loads(line) for line in p.stdout.splitlines() if line.startswith('{')]
    assert p.returncode==0 and len(rows)==1,'Read-only idle diagnosis failed; evidence saved locally'
    print(json.dumps(rows[0],separators=(',',':')))


if __name__=='__main__':main()
