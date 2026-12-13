"""Read-only existing runtime inventory on the eight Pod-C hosts; no NPU kernels."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import json,os
from pathlib import Path
import shutil,subprocess

PROBE=r'''import importlib.metadata as md,json,pathlib,shutil,subprocess,sys
r=dict(python=sys.executable,python_version=sys.version.split()[0],packages={})
for name in ['torch','torch-npu','numpy','ninja','pybind11']:
    try:r['packages'][name]=md.version(name)
    except md.PackageNotFoundError:r['packages'][name]=None
roots=[]
for base in ['/usr/local/Ascend','/opt/ascend']:
    p=pathlib.Path(base)
    if p.is_dir():
        candidates=[p]+list(p.glob('*'))+list(p.glob('ascend-toolkit/*'))
        for candidate in candidates:
            if (candidate/'bin/bisheng').is_file() and str(candidate.resolve()) not in [v['path'] for v in roots]:
                root=candidate.resolve();p=subprocess.run([str(root/'bin/bisheng'),'--version'],capture_output=True,text=True,timeout=5)
                roots.append(dict(path=str(root),compiler_version=p.stdout.splitlines()[:3],hcomm_header=(root/'include/hcomm').exists(),set_env=(root/'set_env.sh').is_file()))
r['toolkits']=roots
r['conda_python_candidates']=[str(p) for base in ['/opt/conda/envs','/root/miniconda3/envs','/opt/miniconda3/envs'] for p in pathlib.Path(base).glob('*/bin/python')][:12]
r['home_hzy_exists']=pathlib.Path('/home/hzy').exists()
print(json.dumps(r))
'''
HOST=r'''import json,pathlib,shutil,subprocess
PROBE=PROBE_VALUE
r=dict(host=HOST_VALUE)
def cmd(a,t=10):
 p=subprocess.run(a,capture_output=True,text=True,timeout=t);return p
p=cmd(['docker','ps','-q']);assert p.returncode==0
ids=p.stdout.split();r['containers']=[]
for cid in ids[:6]:
 p=cmd(['docker','inspect',cid]);c=json.loads(p.stdout)[0]
 row=dict(id=cid,name=c['Name'].lstrip('/'),image_id=c['Image'][:24],mounts=[dict(source=m.get('Source'),destination=m.get('Destination'),type=m.get('Type')) for m in c.get('Mounts',[])])
 p=subprocess.run(['docker','exec','-i',cid,'python3','-'],input=PROBE,capture_output=True,text=True,timeout=25)
 row['python_probe_exit']=p.returncode
 if p.returncode==0:row['runtime']=json.loads(p.stdout)
 else:row['error_excerpt']=p.stderr.splitlines()[-3:]
 r['containers'].append(row)
r['free_bytes_home']=shutil.disk_usage('/home/hzy').free
p=cmd(['npu-smi','info','-l']);r['npu_list']=dict(exit_code=p.returncode,lines=p.stdout.splitlines()[:20])
p=cmd(['ip','-j','-4','address']);r['interfaces']=[dict(name=i['ifname'],addresses=[v['local'] for v in i.get('addr_info',[]) if v.get('family')=='inet']) for i in json.loads(p.stdout)] if p.returncode==0 else []
print(json.dumps(r))
'''
BASTION=r'''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import json,subprocess
HOST=HOST_VALUE
PROBE=PROBE_VALUE
def check(n):
 host='7.248.102.'+str(n)
 source=HOST.replace('HOST_VALUE',repr(host)).replace('PROBE_VALUE',repr(PROBE))
 try:
  p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','UpdateHostKeys=no','-o','ConnectTimeout=8','root@'+host,'python3 -'],input=source,capture_output=True,text=True,timeout=165)
  if p.returncode==0:return json.loads(p.stdout)
  return dict(host=host,probe_exit=p.returncode,error_excerpt=p.stderr.splitlines()[-4:])
 except subprocess.TimeoutExpired:return dict(host=host,error='timeout')
with ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(check,range(57,65)))
print(json.dumps(dict(stage='podc_existing_runtime_inventory',observed_at_utc=datetime.now(timezone.utc).isoformat(),nodes=rows,npu_operator_launched=False,environment_installed=False)))
'''

def main():
 source=BASTION.replace('PROBE_VALUE',repr(PROBE),1).replace('HOST_VALUE',repr(HOST),1)
 compile(source,'bastion_inventory','exec');compile(HOST.replace('HOST_VALUE',repr('host')).replace('PROBE_VALUE',repr(PROBE)),'host_inventory','exec');compile(PROBE,'runtime_inventory','exec')
 pth=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe';ssh=str(pth) if pth.is_file() else shutil.which('ssh')
 work=Path('D:/7_server_check/crose-zone/podc-branch-compare-948612e9');work.mkdir(parents=True,exist_ok=True)
 p=subprocess.run([ssh,'-T','-o','BatchMode=yes','-o','UpdateHostKeys=no','-o','ConnectTimeout=8','-p','8120','root@7.221.134.132','python3 -'],input=source,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=185)
 (work/'inventory.stdout.json').write_text(p.stdout,encoding='utf-8');(work/'inventory.stderr.log').write_text(p.stderr,encoding='utf-8')
 assert p.returncode==0,'Inventory failed; read saved output'
 r=json.loads(p.stdout);r['pc_state_path']=str(work/'inventory.stdout.json')
 git_env=dict(os.environ,GIT_TERMINAL_PROMPT='0')
 q=subprocess.run(['git','ls-remote','https://github.com/SilentEmotion/DeepGEMM-Ascend-private.git','refs/heads/codex/pr43-m256-issue-timer','refs/heads/codex/pr43-urma-m128'],capture_output=True,text=True,timeout=25,env=git_env)
 r['pc_private_git_access']=dict(exit_code=q.returncode,heads=q.stdout.splitlines()[:2])
 print(json.dumps(r))

if __name__=='__main__':main()
