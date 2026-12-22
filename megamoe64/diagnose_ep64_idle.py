"""Read saved idle gate evidence and inspect one proc-mem response per worker."""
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
case=pathlib.Path('/mnt/sfsturbo/tilexr/workspaces/hapi-dhp/runs/clock-ep64-profile-51211142/case-bs1024-f1-opt23-profile1-i1')
receipt=json.loads((case/'execution.json').read_text())
assert receipt['status']=='BLOCKED' and receipt['npu_started'] is False
polls=json.loads((case/'preflight-occupancy.json').read_text())
nodes=[('10.129.108.192',30062),('10.129.107.164',30106),('10.129.111.95',30107),
       ('10.129.111.111',30108),('10.129.111.151',30109),('10.129.110.35',30110),
       ('10.129.104.41',30111),('10.129.107.34',30112)]
historical=[]
for idx in range(8):
    records=[node for poll in polls for node in poll['nodes'] if node['worker']==idx]
    counts=collections.Counter(device['state'] for row in records for device in row.get('devices',[]))
    latest=records[-1] if records else {}
    historical.append({'worker':idx,'polls':len(records),'states':dict(counts),
                       'errors':sum('error' in row for row in records),
                       'latest_devices':latest.get('devices',[])})
NODE=r"""
import json,os,re,subprocess
assert os.environ.get('MA_JOB_NAME')=='ma-job-'+JOB
assert os.environ.get('VC_TASK_INDEX')==str(INDEX)
p=subprocess.run(['npu-smi','info','-t','proc-mem','-i','0'],capture_output=True,text=True,
                 timeout=10,env=dict(os.environ,LC_ALL='C'))
fields=[]
for line in p.stdout.splitlines():
    if ':' in line:
        label=line.split(':',1)[0].strip()
        if label and label not in fields:fields.append(label[:80])
row={'worker':INDEX,'device':0,'exit_code':p.returncode,'stdout_chars':len(p.stdout),
     'stderr_chars':len(p.stderr),'field_names':fields[:16],
     'exact_process_fields':len(re.findall(r'Process id\s*:\s*(\d+)',p.stdout)),
     'casefold_process_fields':len(re.findall(r'Process id\s*:\s*(\d+)',p.stdout,re.I)),
     'exact_npu_id':bool(re.search(r'NPU ID\s*:\s*0(?:\s|$)',p.stdout)),
     'casefold_npu_id':bool(re.search(r'NPU ID\s*:\s*0(?:\s|$)',p.stdout,re.I)),
     'empty_process_marker':bool(re.search(r'No running processes',p.stdout,re.I)),
     'output_excerpt':p.stdout[:320] if not fields else '',
     'query_error_excerpt':p.stderr[:160]}
print(json.dumps(row,separators=(',',':')))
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
    probes=list(pool.map(probe,range(8)))
print(json.dumps({'job_id':JOB,'previous_status':receipt['status'],'tests_started':False,
      'polls':len(polls),'observation_span_seconds':round(polls[-1]['monotonic']-polls[0]['monotonic'],2) if polls else 0,
      'historical':historical,'current_device0_probes':probes},separators=(',',':')))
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
