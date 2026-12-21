# Copyright (c) 2026 TileXR Project.
# 用户授权的八卡合成训练：有界运行、随机数据、不读取数据集，不修改或终止已有任务。
import argparse,datetime,json,shlex,subprocess
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
a=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
assert a['job_id']=='447a1b93-5793-4e51-9ee3-e2ed3d0a3af5'
key=Path('D:/work/盘古训练关键问题/pem/public_huabei3_fp8.pem');assert key.is_file()
stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
local=Path('D:/work/TileXR-results')/a['job_id']/('synthetic-training-'+stamp);local.mkdir(parents=True)
worker=r'''import json,os,sys,time,signal
os.environ.setdefault('OMP_NUM_THREADS','4')
import torch
import torch_npu
rank=int(sys.argv[1]);duration=int(sys.argv[2]);torch.set_num_threads(4)
torch.npu.set_device(rank);torch.manual_seed(1000+rank)
model=torch.nn.Sequential(*[torch.nn.Sequential(torch.nn.Linear(1024,4096),torch.nn.GELU(),torch.nn.Linear(4096,1024),torch.nn.LayerNorm(1024)) for _ in range(8)]).npu(rank)
optimizer=torch.optim.AdamW(model.parameters(),lr=1e-4)
x=torch.randn(2048,1024,device='npu:'+str(rank));target=torch.randn_like(x)
start=time.monotonic();step=0;running=True
def stop(*_):
 global running
 running=False
signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
while running and time.monotonic()-start<duration:
 optimizer.zero_grad(set_to_none=True)
 with torch.autocast(device_type='npu',dtype=torch.bfloat16):
  y=model(x);loss=torch.nn.functional.mse_loss(y.float(),target)
 loss.backward();optimizer.step();step+=1
 if step<=2 or step%100==0:
  torch.npu.synchronize();v=float(loss.detach().cpu());assert torch.isfinite(torch.tensor(v)), 'Nonfinite loss'
  print(json.dumps(dict(rank=rank,step=step,loss=v,elapsed_seconds=round(time.monotonic()-start,2))),flush=True)
torch.npu.synchronize()
print(json.dumps(dict(rank=rank,status='STOPPED',steps=step,elapsed_seconds=round(time.monotonic()-start,2))),flush=True)
'''
remote=r'''import datetime,json,os,signal,socket,subprocess,sys,time
from pathlib import Path
assert socket.gethostname()=='hyperinstance-q5fbm-00004','Environment identity changed'
assert Path('/proc/sys/kernel/random/boot_id').read_text().strip()=='bc07163e-8f78-4e9f-98cc-e064de5c2183'
a=json.loads(sys.argv[1]);root=Path('/home/ma-user/modelarts/user-job-dir/clock')/('synthetic-training-'+a['stamp'])
assert not root.exists(),'Run already exists; inspect it instead of relaunching'
q=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=20)
assert q.returncode==0 and q.stdout.count('No running processes found in NPU')==8,'Devices busy or occupancy unknown'
probe=subprocess.run([sys.executable,'-c','import torch, torch_npu; print(torch.npu.device_count())'],capture_output=True,text=True,timeout=40)
assert probe.returncode==0 and probe.stdout.strip().endswith('8'),'PyTorch NPU environment unavailable'
root.mkdir();(root/'train.py').write_text(a['worker']);(root/'configuration.json').write_text(json.dumps(dict(kind='synthetic_mlp_training_not_pangu',devices=list(range(8)),duration_seconds=3600,checkpoint=False)))
# 探针后重新确认占用；仅管理本次新建的进程组。
q=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=20)
assert q.returncode==0 and q.stdout.count('No running processes found in NPU')==8,'Devices became busy'
procs=[]
try:
 for rank in range(8):
  log=(root/('rank'+str(rank)+'.log')).open('w')
  proc=subprocess.Popen([sys.executable,'-u',str(root/'train.py'),str(rank),'3600'],stdout=log,stderr=subprocess.STDOUT,start_new_session=True,cwd=root)
  log.close();procs.append(proc)
 ledger=dict(kind='synthetic_mlp_training_not_pangu',duration_seconds=3600,root=str(root),ranks=[dict(rank=i,pid=p.pid) for i,p in enumerate(procs)])
 (root/'processes.json').write_text(json.dumps(ledger,indent=2))
 deadline=time.monotonic()+150;verified=[]
 while time.monotonic()<deadline:
  verified=[]
  for rank,proc in enumerate(procs):
   if proc.poll() is not None:raise RuntimeError('Owned training process exited: rank '+str(rank))
   rows=[]
   for line in (root/('rank'+str(rank)+'.log')).read_text(errors='replace').splitlines():
    try:v=json.loads(line)
    except ValueError:continue
    if v.get('step',0)>=2:rows.append(v)
   if rows:verified.append(rows[-1])
  if len(verified)==8:break
  time.sleep(2)
 assert len(verified)==8,'Training startup not verified on all ranks'
 q=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=20)
 result=dict(stage='synthetic_training_started',status='RUNNING',kind=ledger['kind'],duration_seconds=3600,root=str(root),processes=ledger['ranks'],verified_steps=verified,device_query_exit=q.returncode)
 (root/'startup.json').write_text(json.dumps(result,indent=2));print(json.dumps(result),flush=True)
except BaseException:
 for proc in procs:
  if proc.poll() is None:
   try:os.killpg(proc.pid,signal.SIGTERM)
   except ProcessLookupError:pass
 for proc in procs:
  try:proc.wait(timeout=10)
  except subprocess.TimeoutExpired:
   try:os.killpg(proc.pid,signal.SIGKILL)
   except ProcessLookupError:pass
 raise
finally:
 files={f.name:f.read_text(errors='replace')[-16000:] for f in root.glob('*') if f.name in ('configuration.json','processes.json','startup.json') or f.name.startswith('rank')}
 print(json.dumps(dict(stage='training_local_snapshot',files=files)),flush=True)
'''
ssh=['ssh','-T','-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=10','-i',str(key),'-p','30784','root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com']
payload=dict(stamp=stamp,worker=worker)
r=subprocess.run(ssh+['python3 - '+shlex.quote(json.dumps(payload))],input=remote,capture_output=True,text=True,timeout=260)
(local/'transport-stdout.log').write_text(r.stdout,encoding='utf-8');(local/'transport-stderr.log').write_text(r.stderr,encoding='utf-8')
found=False
for line in r.stdout.splitlines():
 try:v=json.loads(line)
 except ValueError:continue
 if v.get('stage')=='synthetic_training_started':print(json.dumps(v),flush=True);found=True
 if v.get('stage')=='training_local_snapshot':
  for name,content in v['files'].items():
   assert Path(name).name==name
   (local/name).write_text(content,encoding='utf-8')
print(json.dumps(dict(stage='synthetic_training_green_saved',green_directory=str(local),ssh_exit=r.returncode,error_excerpt=r.stderr[-1000:] if r.returncode else '')),flush=True)
assert r.returncode==0 and found,'Startup unknown or failed; inspect saved logs and owned process ledger before retry'
