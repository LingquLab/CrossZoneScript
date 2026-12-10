"""宿主机64卡预检并条件执行默认EP64脚本；busy/unknown时绝不启动。"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
import hashlib
import json
from pathlib import Path
import shlex
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'megamoe_pr22'))
from common import HOSTS, connect

REPO = '/home/c00996840/ai/DeepGEMM-Ascend-public'
SCRIPT = REPO + '/scripts/pull_and_run_megamoe_ep64.sh'
TASK = 'pr3-ep64-host-attempt-20261210-r5'

REMOTE_PREFLIGHT = r'''
import hashlib,json,os,re,subprocess
from pathlib import Path
repo=Path(REPO); script=repo/'scripts/pull_and_run_megamoe_ep64.sh'
row=dict(host=HOST,repo=str(repo),script=str(script),status='failed',npu_tests_run=False)
try:
    row['repo_exists']=repo.is_dir() and not repo.is_symlink()
    row['script_exists']=script.is_file() and not script.is_symlink()
    assert row['repo_exists'] and row['script_exists'],'repo_or_script_missing'
    head=subprocess.run(['git','-C',str(repo),'rev-parse','HEAD'],capture_output=True,timeout=10)
    dirty=subprocess.run(['git','-C',str(repo),'status','--porcelain','--untracked-files=all'],capture_output=True,timeout=10)
    row['head']=head.stdout.decode().strip(); row['source_clean']=dirty.returncode==0 and not dirty.stdout.strip()
    row['script_sha256']=hashlib.sha256(script.read_bytes()).hexdigest()
    text=script.read_text(errors='replace')
    row['script_syntax_exit']=subprocess.run(['bash','-n',str(script)],capture_output=True,timeout=10).returncode
    defaults=subprocess.run(['git','-C',str(repo),'show','HEAD:scripts/run_megamoe_ep64.py'],capture_output=True,timeout=10)
    source=defaults.stdout.decode(errors='replace') if defaults.returncode==0 else ''
    row['default_summary']={k:v for k,v in {
        'timer':re.search(r"add_argument\('--timer'.*?default=(\d+)",source,re.S),
        'clock_align':re.search(r"add_argument\('--clock-align'.*?default=(\d+)",source,re.S),
        'port':re.search(r"add_argument\('--port'.*?default=(\d+)",source,re.S),
        'python':re.search(r"set_defaults\(.*?python=([^,\)]+)",source,re.S),
    }.items() if v is None or v is not None}
    for key,val in list(row['default_summary'].items()): row['default_summary'][key]=val.group(1).strip() if val else None
    forbidden=[]
    for pattern in ('141.61.54.','172.27.','/workspace/','deepep_test','container','docker'):
        if pattern in text or pattern in source: forbidden.append(pattern)
    row['forbidden_legacy_paths']=forbidden
    states=[]
    for device in range(8):
        try:
            p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,timeout=4)
            if p.returncode: states.append(dict(device=device,state='unknown',exit_code=p.returncode)); continue
            text=p.stdout.decode(errors='replace')
            labels=re.findall(r'\bProcess id\s*:\s*([^\r\n]*)',text,re.I)
            if not re.search(r'\bNPU ID\s*:\s*'+str(device)+r'(?:\s|$)',text,re.I): states.append(dict(device=device,state='unknown')); continue
            pids=[]
            for label in labels:
                m=re.match(r'([1-9][0-9]*)(?:\s|$)',label.strip())
                if not m: states.append(dict(device=device,state='unknown')); break
                pids.append(int(m.group(1)))
            else: states.append(dict(device=device,state='busy' if pids else 'idle',process_count=len(set(pids))))
        except Exception as exc: states.append(dict(device=device,state='unknown',error_type=type(exc).__name__))
    row['devices']=states
    row['status']='passed' if row['source_clean'] and row['script_syntax_exit']==0 and not forbidden and all(d['state']=='idle' for d in states) else 'blocked'
except Exception as exc:
    row.update(status='blocked',reason=str(exc)[:300],error_type=type(exc).__name__)
print(json.dumps(row))
'''


def china_now():
    return datetime.now(timezone(timedelta(hours=8))).isoformat()


def remote(host, task_dir, execute, run_id):
    client=None
    try:
        client=connect(host); client.get_transport().set_keepalive(15)
        values=dict(HOST=host, REPO=REPO, HOSTS=HOSTS, RUN_ID=run_id)
        code='\n'.join(k+'='+repr(v) for k,v in values.items())+'\n'+REMOTE_PREFLIGHT
        if execute:
            code += r'''
if row['status']=='passed':
    task=Path(TASK_DIR); task.mkdir(parents=True,exist_ok=False)
    log=task/'script.log'
    env=dict(os.environ,http_proxy='http://141.1.209.5:9999',https_proxy='http://141.1.209.5:9999',
             HTTP_PROXY='http://141.1.209.5:9999',HTTPS_PROXY='http://141.1.209.5:9999')
    with log.open('wb') as out:
        p=subprocess.run(['bash',str(script)],cwd=str(repo),env=env,stdout=out,stderr=subprocess.STDOUT,timeout=1500)
    row['run_exit_code']=p.returncode; row['run_log']=str(log); row['npu_tests_run']=True
    row['run_status']='passed' if p.returncode==0 else 'failed'
'''
        values2={'TASK_DIR':REPO+'/run/'+TASK+'-'+host.rsplit('.',1)[1]+'-'+run_id}
        code='\n'.join(k+'='+repr(v) for k,v in values2.items())+'\n'+code
        command='timeout -k 15s '+('1530s' if execute else '90s')+' python3 -u -B -c '+shlex.quote(code)
        stdin,stdout,stderr=client.exec_command(command,timeout=1550 if execute else 110)
        stdin.channel.shutdown_write(); out,err=stdout.read(),stderr.read(); rc=stdout.channel.recv_exit_status()
        (task_dir/(host+'.stdout.log')).write_bytes(out); (task_dir/(host+'.stderr.log')).write_bytes(err)
        row=json.loads(out); row['remote_exit_code']=rc
        if execute and row.get('status')=='passed' and row.get('run_status')=='passed': row['status']='passed'
        return row
    except Exception as exc: return dict(host=host,status='blocked',error_type=type(exc).__name__,reason=str(exc)[:300],npu_tests_run=False)
    finally:
        if client: client.close()


def main():
    run_id=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')+'-'+uuid.uuid4().hex[:8]
    root=Path.cwd()/'run'/TASK/run_id; root.mkdir(parents=True,exist_ok=False)
    with ThreadPoolExecutor(max_workers=8) as pool:
        rows=list(pool.map(lambda h:remote(h,root,False,run_id),HOSTS))
    report=dict(task_id=TASK,phase='preflight',repo=REPO,script=SCRIPT,hosts=HOSTS,started_china=china_now(),nodes=rows,npu_tests_run=False,run_started=False)
    all_idle=all(row.get('status')=='passed' for row in rows)
    report['preflight_status']='passed' if all_idle else 'blocked'
    if all_idle:
        with ThreadPoolExecutor(max_workers=8) as pool:
            run_rows=list(pool.map(lambda h:remote(h,root,True,run_id),HOSTS))
        report['run_started']=True; report['npu_tests_run']=True; report['phase']='default_script_run'; report['nodes']=run_rows
        report['run_status']='passed' if all(row.get('run_status')=='passed' for row in run_rows) else 'failed'
    report['ended_china']=china_now(); report['saved_report']=str(root/'result.json')
    (root/'result.json').write_text(json.dumps(report,indent=2),encoding='utf-8'); print(json.dumps(report))


if __name__=='__main__':main()
