"""Bounded device-fault, occupancy and FP8 identifier evidence."""
import subprocess
from transport import find_ssh
REMOTE=r'''
import collections,hashlib,json,pathlib,re,subprocess
root=pathlib.Path('/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1')
cfg=json.loads((root/'prepare-receipt.json').read_text())
d=root/'fixed-graph-noprof-v3/candidate-bs512-m512-graph-noprof-v3'
r={'read_only':True,'failures':[],'plogs':[],'devices':[]}
pids=set()
for p in sorted(d.glob('output/*/case_00000/normal/progress_rank_*.jsonl')):
 for line in p.read_text(errors='replace').splitlines():
  try:row=json.loads(line)
  except ValueError:continue
  if row.get('phase')=='failed':
   error=row.get('error','');pids.update(int(x) for x in re.findall(r'PID:(\d+)',error))
   if len(r['failures'])<2:r['failures'].append({'rank':row.get('rank'),'phase':row.get('failed_phase'),'error':error[:500]})
pids.add(275957)
for pid in sorted(pids):
 if len(r['plogs'])>=3:break
 for p in list(pathlib.Path('/root/ascend/log/debug/plog').glob(f'plog-{pid}_*.log'))[-1:]:
  with p.open('rb') as f:
   f.seek(max(0,p.stat().st_size-2000000));lines=f.read().decode(errors='replace').splitlines()
  errors=[x[:500] for x in lines if '[ERROR]' in x]
  kernels=[x[:500] for x in lines if 'fault kernel_name=' in x]
  r['plogs'].append({'pid':pid,'file':p.name,'first_errors':errors[:4],'kernel_errors':kernels[:2]})
for i in range(16):
 p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(i)],capture_output=True,text=True,timeout=12)
 ids=[int(x) for x in re.findall(r'Process id\s*:\s*(\d+)',p.stdout)]
 procs=[]
 for pid in ids:
  q=subprocess.run(['ps','-p',str(pid),'-o','pid=,ppid=,stat=,etime=,comm='],capture_output=True,text=True,timeout=5)
  procs.append(q.stdout.strip())
 r['devices'].append({'id':i,'rc':p.returncode,'processes':procs})
source=pathlib.Path(cfg['test_script']).read_text();r['script_sha256']=hashlib.sha256(source.encode()).hexdigest()
markers=('values[:, 0]','values[:, 2]','ids = (','ids +=','reference = payload','assert_close(block[order]')
r['identifier_source']=[{'line':i+1,'text':line.strip()} for i,line in enumerate(source.splitlines()) if any(m in line for m in markers)][:8]
probe="""import torch,json
rows=[]
for b in (128,256,512):
 t=torch.arange(b);hi=t//16;lo=t%16
 q=hi.float().to(torch.float8_e4m3fn).float();decoded=q.to(torch.int64)*16+lo
 bad=(q!=hi).nonzero().flatten()
 rows.append({'batch':b,'changed_identifiers':len(bad),'unique_decoded_tokens':len(decoded.unique()),'examples':[{'token':int(i),'expected_high':int(hi[i]),'fp8_high':float(q[i]),'decoded_token':int(decoded[i])} for i in bad[:5]]})
print(json.dumps(rows))
"""
p=subprocess.run([cfg['baseline_python'],'-c',probe],capture_output=True,text=True,timeout=40,env={**__import__('os').environ,'TORCH_DEVICE_BACKEND_AUTOLOAD':'0'})
r['cpu_fp8_probe']={'rc':p.returncode,'result':json.loads(p.stdout) if p.returncode==0 else p.stderr[-300:]}
output=json.dumps(r,separators=(',',':'));assert len(output.encode())<24000
print(output)
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=REMOTE,capture_output=True,text=True,timeout=330)
if p.returncode:raise RuntimeError(p.stderr[-400:])
print(p.stdout.strip())
