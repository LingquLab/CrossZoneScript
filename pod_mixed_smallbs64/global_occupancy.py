"""Scan all 128 devices; grant only the selected prepared whole-host placement."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import json
from pathlib import Path
import subprocess
from constants import ROOT

ENVIRONMENTS=ALL_ENVIRONMENTS_VALUE

PARTIAL=r'''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import json,pathlib,re,subprocess
def safe(text):
 text=re.sub(r'(https?://)[^\s/@]+:[^\s/@]+@',r'\1[REDACTED]@',text)
 return re.sub(r'(?i)((?:--)?[\w-]*(?:password|passwd|token|secret|api[_-]?key|authorization)[\w-]*(?:=|\s+))[^\s;]+',r'\1[REDACTED]',text)[:1800]
def one(device):
 p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=6);rows=[]
 for pid in sorted(set(map(int,re.findall(r'Process id\s*:\s*(\d+)',p.stdout)))):
  try:
   proc=pathlib.Path('/proc')/str(pid);parent=int(re.search(r'^PPid:\s*(\d+)',(proc/'status').read_text(),re.M)[1])
   rows.append(dict(device=device,pid=pid,parent_pid=parent,command=safe((proc/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace')),parent_command=safe((pathlib.Path('/proc')/str(parent)/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace')) if parent else ''))
  except OSError:rows.append(dict(device=device,pid=pid,process_exited=True))
 return rows
with ThreadPoolExecutor(max_workers=8) as pool:rows=[r for group in pool.map(one,DEVICES_VALUE) for r in group]
folder=pathlib.Path('/dev/shm/npu-status-evidence-948612e9')/STAMP_VALUE;folder.mkdir(parents=True,exist_ok=True)
target=folder/'partial-ownership.json';target.write_text(json.dumps(dict(observed_at_utc=datetime.now(timezone.utc).isoformat(),processes=rows),indent=2))
print(json.dumps(dict(evidence=str(target),process_count=len(rows))))
'''

def inspect_devices(selected):
    try:
        checker=Path(ROOT)/'runtime/check_global128.py'
        argv=['python3','-B',str(checker),'-'] if checker.is_file() else ['/home/hzy/check-npu-status.sh']
        config=json.dumps(dict(version=1,defaults=dict(user='root',port=22,devices=list(range(8)),connect_timeout_seconds=8,probe_timeout_seconds=15),environments=ENVIRONMENTS)) if checker.is_file() else None
        p=subprocess.run(argv,input=config,capture_output=True,text=True,timeout=40)
        assert p.returncode in (0,1,3)
        report=json.loads(p.stdout)
        assert report['summary']['devices']==128 and len(report['environments'])==16
        by_name={n['name']:n for n in report['environments']}
        assert set(by_name)=={n['name'] for n in ENVIRONMENTS}
        nodes=[]
        for env in ENVIRONMENTS:
            devices=by_name[env['name']]['devices'];assert len(devices)==8
            counts={k:sum(d['state']==state for d in devices) for k,state in [('idle','idle'),('busy','busy'),('indeterminate','unknown')]}
            assert sum(counts.values())==8
            nodes.append(dict(host=env['host'],pod=env['name'].rsplit('-',1)[0],counts=counts,all_idle=counts['idle']==8,devices=devices))
    except Exception as exc:
        nodes=[dict(host=n['host'],pod=n['name'].rsplit('-',1)[0],counts=dict(idle=0,busy=0,indeterminate=8),all_idle=False,error_type=type(exc).__name__) for n in ENVIRONMENTS]
    partial=[n for n in nodes if 0<n['counts']['busy']<8]
    stamp='global128-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    envs={n['host']:n for n in ENVIRONMENTS}
    def evidence(node):
        env=envs[node['host']];devices=[d['id'] for d in node['devices'] if d['state']=='busy']
        source=PARTIAL.replace('DEVICES_VALUE',repr(devices)).replace('STAMP_VALUE',repr(stamp))
        try:
            p=subprocess.run(['ssh','-T','-p',str(env.get('port',22)),'-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+env['host'],'python3 -B -'],input=source,capture_output=True,text=True,timeout=18)
            assert p.returncode==0
            return dict(host=env['host'],devices=devices,**json.loads(p.stdout))
        except Exception as exc:return dict(host=env['host'],devices=devices,error_type=type(exc).__name__)
    with ThreadPoolExecutor(max_workers=16) as pool:ownership=list(pool.map(evidence,partial))
    statuses={n['host']:n['all_idle'] for n in nodes}
    summary=dict(environments=16,devices=128,idle=sum(n['counts']['idle'] for n in nodes),busy=sum(n['counts']['busy'] for n in nodes),unknown=sum(n['counts']['indeterminate'] for n in nodes))
    result=dict(observed_at_utc=datetime.now(timezone.utc).isoformat(),safe_to_use=bool(selected) and all(statuses.get(h,False) for h in selected),summary=summary,environments=nodes,partial_ownership=ownership,selected_hosts=list(selected))
    target=Path(ROOT)/'runtime/global-resource-latest.json';temp=target.with_suffix('.tmp');temp.write_text(json.dumps(result));temp.replace(target)
    return result
