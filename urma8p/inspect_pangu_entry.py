# Copyright (c) 2026 TileXR Project.
# 只读发现用户授权环境中的训练入口，保存完整诊断到绿区，不启动或终止进程。
import argparse,datetime,json,subprocess
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
a=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
assert a['job_id']=='447a1b93-5793-4e51-9ee3-e2ed3d0a3af5'
key=Path('D:/work/盘古训练关键问题/pem/public_huabei3_fp8.pem');assert key.is_file()
out=Path('D:/work/TileXR-results')/a['job_id']/('training-discovery-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ'));out.mkdir(parents=True)
code=r'''import os,json,socket,subprocess,time
from pathlib import Path
assert socket.gethostname()=='hyperinstance-q5fbm-00004','Environment identity changed'
assert Path('/proc/sys/kernel/random/boot_id').read_text().strip()=='bc07163e-8f78-4e9f-98cc-e064de5c2183'
q=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=20)
roots=[str(Path('/home/ma-user/modelarts/user-job-dir/clock').resolve()),'/root/ascend','/home/ma-user/work']
entries=[];top={};seen=0;started=time.monotonic()
import re
init=Path('/root/train_ln_init.sh')
lines=init.read_text(errors='replace').splitlines() if init.is_file() else []
selected=[dict(line=i+1,text=l[:250]) for i,l in enumerate(lines) if l.strip() and not l.lstrip().startswith('#') and not re.search(r'token|secret|password|credential|private.key|access.key',l,re.I)][:7]
print(json.dumps(dict(stage='training_init_inspection',path=str(init),relevant_lines=selected)))
for base in roots:
 b=Path(base)
 if not b.is_dir():continue
 top[base]=sorted(x.name for x in b.iterdir() if not x.name.startswith('.'))[:60]
 for d,dirs,files in os.walk(base):
  depth=len(Path(d).relative_to(b).parts)
  dirs[:]=[x for x in dirs if not x.startswith('.') and x not in ('modelarts-dev','anaconda3','site-packages','node_modules','checkpoints','logs','datasets','build','reference') and not x.startswith('urma8p-') and depth<5]
  for name in files:
   seen+=1
   if seen>30000 or time.monotonic()-started>25:dirs[:]=[];break
   if any(s in name.lower() for s in ('pangu','pretrain','train','launch','start')) and Path(name).suffix in ('.sh','.py','.yaml','.yml','.json'):
    f=Path(d)/name
    if f.is_file():entries.append(dict(path=str(f),bytes=f.stat().st_size))
  if seen>30000 or time.monotonic()-started>25:break
 if seen>30000 or time.monotonic()-started>25:break
print(json.dumps(dict(stage='pangu_entry_discovery',hostname=socket.gethostname(),device_query_exit=q.returncode,idle_device_count=q.stdout.count('No running processes found in NPU'),directory_entries=top,candidates=entries[:100],files_examined=seen,scan_bounded=seen>30000 or time.monotonic()-started>25)))
'''
cmd=['ssh','-T','-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=10','-i',str(key),'-p','30784','root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com','python3 -']
r=subprocess.run(cmd,input=code,capture_output=True,text=True,timeout=65)
(out/'stdout.log').write_text(r.stdout,encoding='utf-8');(out/'stderr.log').write_text(r.stderr,encoding='utf-8')
values=[]
for line in r.stdout.splitlines():
 try:v=json.loads(line)
 except ValueError:continue
 if isinstance(v,dict) and v.get('stage') in ('pangu_entry_discovery','training_init_inspection'):values.append(v)
for v in values:print(json.dumps(v),flush=True)
print(json.dumps(dict(stage='pangu_discovery_saved',ssh_exit=r.returncode,green_directory=str(out),error_excerpt=r.stderr[-700:] if r.returncode else '')),flush=True)
assert r.returncode==0 and len(values)==2,'Discovery failed; inspect saved green evidence'
