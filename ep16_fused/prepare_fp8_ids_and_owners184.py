"""Prepare exact FP8 row IDs in a private test copy and identify competing jobs."""
import subprocess
from transport import find_ssh
REMOTE=r'''
import ast,hashlib,json,os,pathlib,re,shutil,subprocess,time
root=pathlib.Path('/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1')
cfg=json.loads((root/'prepare-receipt.json').read_text());original=pathlib.Path(cfg['test_script'])
assert hashlib.sha256(original.read_bytes()).hexdigest()==cfg['test_script_sha256']
d=root/'fp8-exact-ids-v1';assert not d.exists(), 'Private corrected test already exists; inspect before retry'
shutil.copytree(original.parent,d/'tests/elastic')
p=d/'tests/elastic'/original.name;s=p.read_text()
old='    values[:, 2], values[:, 3] = tokens // 16, tokens % 16'
new='    values[:, 2], values[:, 3] = tokens // 32 - 8, tokens % 32 - 16'
assert s.count(old)==1, 'Unexpected payload encoding'
s=s.replace(old,new)
old='            ids += identifiers[:, 2].to(torch.int64) * 16 + identifiers[:, 3].to(torch.int64)'
new='            ids += (identifiers[:, 2].to(torch.int64) + 8) * 32 + identifiers[:, 3].to(torch.int64) + 16'
assert s.count(old)==1, 'Unexpected identifier decoding'
s=s.replace(old,new);compile(s,str(p),'exec');p.write_text(s)
node=next(n for n in ast.parse(s).body if isinstance(n,ast.FunctionDef) and n.name=='payload')
probe=ast.unparse(node)+'''
import torch,json
results=[]
for b in (128,256,512):
 sources=torch.arange(16).repeat_interleave(b);tokens=torch.arange(b).repeat(16)
 values=payload(sources,tokens,8,torch.float32)
 restored=values.to(torch.float8_e4m3fn).float()
 decoded=(restored[:,0].long()*16+restored[:,1].long())*b+(restored[:,2].long()+8)*32+restored[:,3].long()+16
 assert torch.equal(values,restored)
 assert torch.equal(decoded,torch.arange(16*b))
 assert len(decoded.unique())==16*b
 results.append({'batch':b,'rows':16*b,'exact_fp8_roundtrip':True,'unique_ids':len(decoded.unique())})
print(json.dumps(results))
'''
q=subprocess.run([cfg['baseline_python'],'-c',probe],capture_output=True,text=True,timeout=50,env={**os.environ,'TORCH_DEVICE_BACKEND_AUTOLOAD':'0'})
assert q.returncode==0, q.stderr[-400:]
r={'device_launch':False,'corrected_test_script':str(p),'corrected_test_sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'original_test_sha256':cfg['test_script_sha256'],'cpu_validation':json.loads(q.stdout),'devices':[],'ancestors':[],'checked_at':time.time()}
boot=next(int(l.split()[1]) for l in pathlib.Path('/proc/stat').read_text().splitlines() if l.startswith('btime '));hz=os.sysconf('SC_CLK_TCK');seen=set()
for i in range(16):
 q=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(i)],capture_output=True,text=True,timeout=12)
 pids=[int(x) for x in re.findall(r'Process id\s*:\s*(\d+)',q.stdout)];r['devices'].append({'id':i,'rc':q.returncode,'pids':pids})
 for pid in pids:
  for depth in range(6):
   if pid<2 or pid in seen:break
   seen.add(pid);proc=pathlib.Path('/proc')/str(pid)
   try:
    fields=(proc/'stat').read_text().split(') ',1)[1].split();args=[a.decode(errors='replace') for a in (proc/'cmdline').read_bytes().split(b'\0') if a]
    cwd=(proc/'cwd').resolve();row={'pid':pid,'ppid':int(fields[1]),'start_ticks':fields[19],'start_epoch':boot+int(fields[19])/hz,'comm':(proc/'comm').read_text().strip(),'exe':str((proc/'exe').resolve()),'cwd':str(cwd),'scripts':[pathlib.Path(a).name for a in args if a.endswith(('.py','.sh'))]}
    if 'run_tests.py' in row['scripts']:
     f=cwd/'run_tests.py';row['script_sha256']=hashlib.sha256(f.read_bytes()).hexdigest() if f.exists() else None
    r['ancestors'].append(row);pid=row['ppid']
   except (OSError,ValueError,IndexError):break
(d/'prepare-receipt.json').write_text(json.dumps(r,indent=2))
output=json.dumps(r,separators=(',',':'));assert len(output.encode())<30000;print(output)
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=REMOTE,capture_output=True,text=True,timeout=360)
if p.returncode:raise RuntimeError(p.stderr[-600:])
print(p.stdout.strip())
