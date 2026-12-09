"""Bounded read-only first-failure evidence for the completed BS32 attempt."""
import json,pathlib,subprocess
from transport import find_ssh
REMOTE=r'''
import collections,json,pathlib,re,time
root=pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host81-v1/ll-st-bs32-m256-clock-v1')
r=json.loads((root/'test-receipt.json').read_text());assert r['exit_code']!=0 and r['posttest_occupancy_exit_code']==0
out={'revision':r['revision'],'read_only':True,'run_root':str(root),'status':r['status'],'exit_code':r['exit_code'],'evidence':[],'rank_failures':[],'log_candidates':[]}
pattern=re.compile(r'error|failed|invalid|hcomm|roce|rdma|netaddr|ip address|socket|bootstrap|create.*qp',re.I)
for name in ['test.stdout.log','test.stderr.log']:
 p=root/name;raw=p.read_text(errors='replace')[-1000000:];lines=raw.splitlines();picked=[]
 for line in lines:
  if pattern.search(line):
   line=re.sub(r'\x1b\[[0-9;]*m','',line)
   if line[:700] not in picked:picked.append(line[:450])
 out['evidence'].append({'file':str(p),'lines':picked[:12]})
for p in sorted((root/'output').glob('**/progress_rank_*.jsonl'))[:16]:
 for line in p.read_text(errors='replace').splitlines():
  try:d=json.loads(line)
  except ValueError:continue
  if d.get('phase')=='failed':out['rank_failures'].append({k:d[k] for k in ['rank','phase','failed_phase','error'] if k in d})
start=r['started']-30;end=r['started']+r['elapsed_seconds']+30
for base in [root, pathlib.Path('/root/ascend/log'),pathlib.Path('/root/log/ascend'),pathlib.Path('/var/log/npu'),pathlib.Path('/root/shmem/log')]:
 if not base.is_dir():continue
 checked=0
 for p in base.rglob('*'):
  checked+=1
  if checked>3000:break
  if p.is_file() and start<=p.stat().st_mtime<=end and p.suffix in ['.log','.txt']:
   out['log_candidates'].append({'file':str(p),'bytes':p.stat().st_size})
   if len(out['log_candidates'])>=25:break
sdk_errors=[]
for item in out['log_candidates']:
 p=pathlib.Path(item['file'])
 if 'shmem' not in str(p).lower():continue
 lines=p.read_text(errors='replace')[-250000:].splitlines()
 for line in lines:
  if re.search(r'error|failed|invalid|alloc.*mem|bootstrap|netaddr',line,re.I):
   sdk_errors.append({'file':str(p),'line':line[:500]})
   if len(sdk_errors)>=16:break
 if len(sdk_errors)>=16:break
out['sdk_errors']=sdk_errors
text=json.dumps(out,separators=(',',':'));assert len(text.encode())<32000
print(text)
'''
p=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=REMOTE,text=True,capture_output=True,timeout=120)
pathlib.Path('failure81-read.stdout.log').write_text(p.stdout,encoding='utf-8');pathlib.Path('failure81-read.stderr.log').write_text(p.stderr,encoding='utf-8')
assert p.returncode==0,'Read-only saved-failure retrieval failed'
print(json.dumps(json.loads(p.stdout),separators=(',',':')))
