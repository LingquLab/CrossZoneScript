"""CPU-only, exact source deployment and offline build on the authorized green job."""
from pathlib import Path
import hashlib,json,os,shlex,subprocess,time
ROOT=Path('ep64-132861d-build');ROOT.mkdir(exist_ok=True)
remote=r'''
import os,pathlib,subprocess,json,hashlib,socket,time
expected='ma-job-4f641ec7-305a-4eee-9f78-2b663351d044'
assert any(expected in v for k,v in os.environ.items() if 'JOB' in k),'unexpected ModelArts job identity'
assert socket.gethostname()=='hyperinstance-q5fbm-00001'
root=pathlib.Path('/mnt/sfsturbo/codex/ma-4f641ec7/pooled-full5-132861d')
root.mkdir(parents=True,exist_ok=True)
source=root/'source';build=root/'build';build.mkdir(exist_ok=True)
revision='132861d9c2a93efb76dec0a8b4d0aafbdc50b3ff'
def run(args,label,timeout=120,env=None):
    with (root/(label+'.stdout')).open('w') as out,(root/(label+'.stderr')).open('w') as err:
        p=subprocess.run(args,stdout=out,stderr=err,text=True,timeout=timeout,env=env)
    if p.returncode:
        lines=(root/(label+'.stderr')).read_text(errors='replace').splitlines()
        errors=[x[:300] for x in lines if 'error:' in x or 'fatal:' in x or 'not found' in x][-6:]
        print(json.dumps({'status':'FAIL','phase':label,'exit_code':p.returncode,'errors':errors,'logs':str(root)}),flush=True)
        raise SystemExit(1)
if not (source/'.git').is_dir():
    assert not source.exists(),'source exists without git; preserving it'
    run(['git','clone','--no-checkout','--single-branch','--branch','codex/megamoe-pooled-dev','https://github.com/LingquLab/DeepGEMM-Ascend.git',str(source)],'clone')
run(['git','-C',str(source),'fetch','origin',revision],'fetch')
if subprocess.check_output(['git','-C',str(source),'status','--porcelain'],text=True).strip():
    raise RuntimeError('candidate has local edits; refusing overwrite')
run(['git','-C',str(source),'checkout','--detach',revision],'checkout')
assert subprocess.check_output(['git','-C',str(source),'rev-parse','HEAD'],text=True).strip()==revision
prefixes=[pathlib.Path('/mnt/sfsturbo/tilexr/workspaces/hapi-dhp/installs/tilexr-sdk-2018be38c187'),pathlib.Path('/mnt/sfsturbo/tilexr/workspaces/c00996840/installs/tilexr-sdk'),pathlib.Path('/mnt/sfsturbo/tilexr/workspaces/admin/installs/tilexr-rx64p')]
required=['TileXRCommInitRankWithSharedQpDomain','TileXRGetCommArgsHost','TileXRGetUDMARegistryHost','TileXRCommHostAllGatherTimeout']
rows=[];sdk=None
for prefix in prefixes:
    lib=prefix/'lib64/libtile-comm.so'
    if not lib.is_file():continue
    p=subprocess.run(['nm','-D',str(lib)],capture_output=True,text=True,timeout=30)
    symbols={s:any(s in line for line in p.stdout.splitlines()) for s in required}
    headers=all((prefix/'include'/h).is_file() for h in ['tilexr/comm/api.h','tilexr/comm/udma/device/api.h'])
    row={'prefix':str(prefix),'required_symbols':symbols,'headers':headers,'sha256':hashlib.sha256(lib.read_bytes()).hexdigest()}
    rows.append(row)
    if headers and all(symbols.values()) and sdk is None:sdk=prefix
(root/'sdk-candidates.json').write_text(json.dumps(rows,indent=2))
if sdk is None:
    print(json.dumps({'status':'BLOCKED','phase':'TileXR SDK selection','sdk_candidates':rows,'npu_workload_started':False}),flush=True)
    raise SystemExit(1)
env=os.environ.copy();env['TILEXR_PREFIX']=str(sdk)
command='source /usr/local/Ascend/cann-9.2.2/set_env.sh && bash '+__import__('shlex').quote(str(source/'tests/megamoe_pooled/run_full5_distributed.sh'))+' build '+__import__('shlex').quote(str(build))
run(['bash','-lc',command],'offline-build',timeout=420,env=env)
files={p.name:{'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in build.iterdir() if p.is_file()}
result={'status':'PASS','scope':'Exact source checkout and CPU offline compile/link only','source_revision':revision,'root':str(root),'toolkit':'/usr/local/Ascend/cann-9.2.2','tilexr_prefix':str(sdk),'tilexr_sha256':next(x['sha256'] for x in rows if x['prefix']==str(sdk)),'files':files,'npu_workload_started':False,'utc':time.time()}
(root/'build-result.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result),flush=True)
'''
ssh=Path('C:/Windows/System32/OpenSSH/ssh.exe');key=Path.home()/'.ssh/public_huabei3_fp8.pem'
assert ssh.is_file() and key.is_file()
args=[str(ssh),'-o','BatchMode=yes','-o','ConnectTimeout=10','-o','StrictHostKeyChecking=no','-o','UserKnownHostsFile=/dev/null','-i',str(key),'-p','32557','root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com',shlex.join(['python3','-c',remote])]
with (ROOT/'ssh.stdout').open('w',encoding='utf-8') as out,(ROOT/'ssh.stderr').open('w',encoding='utf-8') as err:
    proc=subprocess.run(args,stdout=out,stderr=err,text=True,timeout=510)
records=[]
for line in (ROOT/'ssh.stdout').read_text(encoding='utf-8',errors='replace').splitlines():
    if line.startswith('{'):
        try:records.append(json.loads(line))
        except ValueError:pass
result={'scope':'Authorized job exact source deployment and offline build only; no NPU workload','ssh_exit':proc.returncode,'records':records[-2:]}
(ROOT/'result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
print(json.dumps(result),flush=True)
assert proc.returncode==0,'offline deployment/build failed; detailed green-local receipts preserved'
