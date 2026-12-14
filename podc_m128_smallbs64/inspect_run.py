"""Inspect saved deployment and benchmark evidence without relaunching tests."""
import json
from pathlib import Path
import sys
import config
from prepare_run import WORK
sys.path.append(str(Path(__file__).parent.parent/'podc_dataflag_compare'))
from transport import jump

TASK='podc-m128-smallbs64-resume-and-run-20261214'


def main():
    out=dict(stage='m128_smallbs64_saved_run_diagnostics',read_only=True,test_relaunched=False,pc_saved={})
    for name in ['offline-state.json','two-hour-campaign-result.json',*[f'bs{bs}-group-state.json' for bs in (32,64,128)]]:
        path=WORK/name
        if path.is_file():
            value=json.loads(path.read_text(encoding='utf-8'))
            if name=='offline-state.json':
                value={key:value.get(key) for key in ['stage','pass_','commits','world','batch_sizes','observed_at_utc','build_reused']}
            out['pc_saved'][name]=value
    runs=next((p for p in Path(__file__).resolve().parents if p.name=='runs'),None)
    if runs:
        capture=runs/TASK/'1'/'execution'
        out['capture_files']=[]
        for p in capture.iterdir() if capture.is_dir() else []:
            if p.is_file():
                row=dict(name=p.name,bytes=p.stat().st_size)
                if p.name=='stderr.log':row['tail']=p.read_bytes()[-4500:].decode(errors='replace')
                out['capture_files'].append(row)
    code='''from concurrent.futures import ThreadPoolExecutor
import json,pathlib,subprocess,sys
root=pathlib.Path(ROOT_VALUE);runtime=root/'runtime';out={};state={}
for name in ['offline-state.json','deployment-state.json','runtime-preparation-state.json','benchmark-state.json','two-hour-campaign-once.json','runtime/two-hour-campaign-started-once.json']:
 p=root/name
 if p.is_file():
  value=json.loads(p.read_text());out[name]=value
  if name=='benchmark-state.json':
   state=value
   out[name]={k:v for k,v in value.items() if k not in ['resource_conflict_history','campaign_attempts']}
   out[name]['campaign_attempt_count']=len(value.get('campaign_attempts',[]))
   out[name]['campaign_attempts']=value.get('campaign_attempts',[])[-5:]
  elif name.endswith('-once.json'):out[name]=value
  else:
   out[name]={k:value.get(k) for k in ['stage','pass_','commits','world','batch_sizes','observed_at_utc','npu_initialized'] if k in value}
   out[name]['verified_hosts']=len(value.get('nodes',value.get('deployment',{}).get('nodes',[])))
active=[]
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdecimal():continue
 try:
  args=(p/'cmdline').read_bytes().decode(errors='replace').split(chr(0))
  if any(str(root/name) in args for name in ['prepare_bastion.py','runtime/run_server.py','runtime/bounded_campaign_server.py','runtime/resource_retry_server.py','build_server.py']):active.append(dict(pid=int(p.name),process=(p/'comm').read_text().strip()))
 except OSError:pass
out['active_controllers']=active
case=state.get('active_case',{});run=case.get('run_id')
def one(host):
 source='import pathlib,json,os\\nroot=pathlib.Path('+repr(str(runtime))+');active=[]\\nfor p in pathlib.Path("/proc").iterdir():\\n if not p.name.isdecimal():continue\\n try:\\n  args=(p/"cmdline").read_bytes().decode(errors="replace").split(chr(0))\\n  if any(str(root/name) in args for name in ["worker.py","launch.py","lease.py"]):active.append(int(p.name))\\n except OSError:pass\\ns=os.statvfs("/home/hzy");print(json.dumps(dict(active_task_processes=active,available_bytes=s.f_bavail*s.f_frsize)))'
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 -B -'],input=source,capture_output=True,text=True,timeout=30)
 assert p.returncode==0,p.stderr[-600:]
 result=dict(host=host,**json.loads(p.stdout))
 if run and (runtime/'controller.py').is_file():
  sys.path.insert(0,str(runtime));import controller
  data=controller.collect(host,HOSTS_VALUE.index(host),run)
  result['case']=dict(rank_count=len(data['rows']),abort=data.get('abort_request'),exit_code=data.get('exit_code'),stage_counts={s:sum(r['stage']==s for r in data['rows']) for s in {r['stage'] for r in data['rows']}},errors=[dict(rank=r['rank'],stage=r['stage'],error_type=r.get('error_type'),error=(r.get('error') or '')[-1800:]) for r in data['rows'] if r.get('error_type')][:2])
 return result
with ThreadPoolExecutor(max_workers=8) as pool:out['nodes']=list(pool.map(one,HOSTS_VALUE))
print(json.dumps(out))
'''.replace('ROOT_VALUE',repr(config.ROOT)).replace('HOSTS_VALUE',repr(config.HOSTS))
    out['saved']=jump(code,140)
    payload=json.dumps(out);assert len(payload.encode())<60000
    print(payload)


if __name__=='__main__':
    main()
