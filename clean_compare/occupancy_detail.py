"""Read-only inventory of model processes occupying the eight allocated EP64 hosts."""
import argparse,json,sys
from pathlib import Path

HOST=r'''
import collections,concurrent.futures,json,os,pathlib,pwd,re,subprocess,time
MODEL_FLAGS={'--model','--model-path','--model_path','--served-model-name','--served_model_name'}
def process(pid):
 p=pathlib.Path('/proc')/str(pid)
 try:
  stat=(p/'stat').read_text().rsplit(')',1)[1].split();start=stat[19];parent=int(stat[1]);uid=p.stat().st_uid
  command=[v.decode(errors='replace') for v in (p/'cmdline').read_bytes().split(b'\0') if v]
  name=(p/'comm').read_text().strip();models=[]
  for i,value in enumerate(command):
   if value in MODEL_FLAGS and i+1<len(command) and not command[i+1].startswith('-'):models.append(command[i+1].split('?',1)[0][:160])
   elif any(value.startswith(flag+'=') for flag in MODEL_FLAGS):models.append(value.split('=',1)[1].split('?',1)[0][:160])
   elif value=='serve' and i+1<len(command) and not command[i+1].startswith('-'):models.append(command[i+1].split('?',1)[0][:160])
  try:login=int((p/'loginuid').read_text());login=pwd.getpwuid(login).pw_name if login!=4294967295 else None
  except (OSError,ValueError,KeyError):login=None
  try:user=pwd.getpwuid(uid).pw_name
  except KeyError:user=str(uid)
  return dict(pid=pid,start_time=start,parent_pid=parent,linux_user=user,login_user=login,name=name[:80],models=sorted(set(models)))
 except (OSError,ValueError,IndexError):return None

def query(device):
 try:
  p=subprocess.run(['/usr/local/sbin/npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=8)
  if p.returncode:return dict(device=device,state='unknown',pids=[])
  ids=sorted(set(int(v) for v in re.findall(r'(?im)Process id\s*:\s*(\d+)',p.stdout)))
  state='busy' if ids else ('idle' if 'No process in device.' in p.stdout else 'unknown')
  return dict(device=device,state=state,pids=ids)
 except (OSError,subprocess.TimeoutExpired):return dict(device=device,state='unknown',pids=[])
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:devices=list(pool.map(query,range(8)))
by_pid=collections.defaultdict(list)
for row in devices:
 for pid in row['pids']:by_pid[pid].append(row['device'])
groups={}
for pid,device_ids in by_pid.items():
 row=process(pid)
 if row is None:continue
 models=set(row['models']);parents=[];parent=row['parent_pid'];seen={pid}
 for _ in range(5):
  if parent<=1 or parent in seen:break
  seen.add(parent);ancestor=process(parent)
  if ancestor is None:break
  models.update(ancestor['models']);parents.append(ancestor['name']);parent=ancestor['parent_pid']
 key=(row['linux_user'],row['login_user'],row['name'],tuple(sorted(models)))
 item=groups.setdefault(key,dict(linux_user=row['linux_user'],login_user=row['login_user'],process_name=row['name'],model_names=sorted(models),process_count=0,pids_sample=[],devices=set(),human_owner='not_established_from_process_metadata'))
 item['process_count']+=1;item['devices'].update(device_ids)
 if len(item['pids_sample'])<4:item['pids_sample'].append(pid)
for row in groups.values():row['devices']=sorted(row['devices'])
print(json.dumps(dict(node=NODE,host='7.248.102.'+str(57+NODE),read_only=True,checked_at_epoch=time.time(),devices=[dict(device=r['device'],state=r['state'],process_count=len(r['pids'])) for r in devices],process_groups=list(groups.values())[:8],additional_groups=max(0,len(groups)-8),model_identification_complete=all(r['model_names'] for r in groups.values()),human_owner_identification_complete=False)))
'''
REMOTE=r'''
import concurrent.futures,json,subprocess
def one(node):
 code='NODE='+str(node)+'\n'+HOST
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.'+str(57+node),'python3 -'],input=code,text=True,capture_output=True,timeout=40)
 return json.loads(p.stdout) if p.returncode==0 else dict(node=node,query_failed=True)
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(one,range(8)))
print(json.dumps(dict(read_only=True,new_npu_work=False,processes_terminated=False,nodes=nodes)))
'''

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True);args=json.loads(Path(parser.parse_args().args_file).read_text());here=Path(__file__).resolve().parent
 sys.path.insert(0,str(here.parent/'mega_env'));sys.path.insert(0,str(here));import run
 result=run.invoke(args,'HOST='+repr(HOST)+'\n'+REMOTE,65)
 (Path.cwd()/'small-bs-allocated-occupancy-20261218.json').write_text(json.dumps(result))
 encoded=json.dumps(result,separators=(',',':'));assert len(encoded.encode())<16000;print(encoded)
if __name__=='__main__':main()
