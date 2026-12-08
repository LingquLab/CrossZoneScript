"""Read checkpointed packet batches and first failure, without replay or signals."""
import json
from pathlib import Path
root=Path('/root/deepep-build-validation/ubx-ep16-urma-topology-validation-86d7606-host81-v1')
def read(path):
 try:return json.loads(path.read_text())
 except (FileNotFoundError,json.JSONDecodeError):return None
out=dict(read_only=True,device_launch=False,test_reexecuted=False)
runs=sorted(root.glob('rank0-fanout-full-*'));out['run_count']=len(runs)
if runs:
 run=runs[-1];out['run']=run.name;r=read(run/'receipt.json') or {}
 out['receipt']={k:r[k] for k in ('status','phase','device_exit_code','error','pre','post','completed_cases','waiting_before','max_pair_bound_ns','max_start_skew_ns') if k in r}
 active=read(run/'active.json') or {};out['active']={'label':active.get('label'),'process_exists':Path('/proc/'+str(active.get('pgid',0))).exists()}
 out['batches']={}
 for packet in (4096,8192,16384):
  d=read(run/('packet'+str(packet)+'.json'))
  if not d:continue
  brief={k:d[k] for k in ('status','current_case','failed_case') if k in d};brief['completed_rows']=len(d.get('results',[]))
  if d.get('alignment_failure'):
   rows=d['alignment_failure']['ranks'];brief['alignment_errors']=list(dict.fromkeys(error for a in rows for error in a.get('errors',[]) if error))[:5]
  out['batches'][str(packet)]=brief
 label=r.get('phase','');log=run/(label+'.log')
 if log.exists():
  lines=log.read_text(errors='replace').splitlines();out['log_lines']=len(lines)
  hits=[i for i,s in enumerate(lines) if 'Traceback (most recent call last)' in s]
  excerpt=lines[hits[0]:hits[0]+17] if hits else [s for s in lines if 'error:' in s or 'RuntimeError' in s][:7]
  out['first_exception']=[s[:230] for s in excerpt]
 clocks=sorted((run/'clock').glob('*/rank_*.json'),key=lambda p:p.stat().st_mtime)
 if clocks:
  d=read(clocks[-1]) or {};out['last_clock']={'path':clocks[-1].relative_to(run).as_posix(),**{k:d[k] for k in ('rank','phase','window','errors') if k in d}}
  for field in ('admission','models'):
   if field in d:out['last_clock'][field+'_errors']=[a.get('error') for a in d[field] if a.get('error')]
count=0
for p in Path('/proc').iterdir():
 if not p.name.isdigit():continue
 try:c=(p/'cmdline').read_bytes()
 except (FileNotFoundError,ProcessLookupError,PermissionError):continue
 if str(root).encode() in c:count+=1
out['owned_root_processes']=count
text=json.dumps(out,ensure_ascii=True,separators=(',',':'))
if len(text.encode())>3800:
 out['first_exception']=out.get('first_exception',[])[:11];text=json.dumps(out,ensure_ascii=True,separators=(',',':'))
assert len(text.encode())<3800
print(text)
