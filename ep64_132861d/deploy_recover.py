"""Stage a checked public source archive over authorized SSH; CPU build only."""
from pathlib import Path
import hashlib,io,json,os,shlex,subprocess,tarfile
here=Path(__file__).resolve().parent
saved=Path('ep64-132861d-build-recovery1');saved.mkdir(exist_ok=True)
prior=Path('ep64-132861d-build/ssh.stderr')
prior_errors=[]
if prior.is_file():
    prior_errors=[s[:650] for s in prior.read_text(encoding='utf-8',errors='replace').splitlines() if s.startswith(('subprocess.TimeoutExpired','AssertionError','RuntimeError'))][-2:]
archive=here/'source-132861d.tar.gz'
assert hashlib.sha256(archive.read_bytes()).hexdigest()=='e94a178fa51e71465455d72843ff2080a3b9e6613cd528e99d27e0eb29bee4cf'
operator=os.environ.get('USERNAME') or os.environ.get('USER')
assert operator and all(c.isalnum() or c in '-_' for c in operator)
buf=io.BytesIO()
with tarfile.open(fileobj=buf,mode='w') as tar:
    for name in ['source-132861d.tar.gz','make_continuous_bridge.py','perf_rank.py']:
        tar.add(here/name,arcname=name,recursive=False)
remote=r'''
import pathlib,sys,tarfile,os,subprocess,socket,hashlib,json,time,shlex,shutil,traceback
operator=sys.argv[1]
expected='ma-job-4f641ec7-305a-4eee-9f78-2b663351d044'
assert any(expected in v for k,v in os.environ.items() if 'JOB' in k),'unexpected job'
assert socket.gethostname()=='hyperinstance-q5fbm-00001','unexpected entry node'
base=pathlib.Path('/mnt/sfsturbo/tilexr/workspaces')/operator
root=base/'repos'/'deepgemm-pooled-132861d-4f641ec7'
local=pathlib.Path('/tmp/tilexr')/operator/expected/'full5-132861d'
local.mkdir(parents=True,exist_ok=True);root.mkdir(parents=True,exist_ok=True)
stage=local/'incoming-recovery1';stage.mkdir(exist_ok=False)
with tarfile.open(fileobj=sys.stdin.buffer,mode='r|') as tar:
    for member in tar:
        assert member.isfile() and pathlib.PurePosixPath(member.name).name==member.name
        f=tar.extractfile(member);assert f is not None
        (stage/member.name).write_bytes(f.read())
assert hashlib.sha256((stage/'source-132861d.tar.gz').read_bytes()).hexdigest()=='e94a178fa51e71465455d72843ff2080a3b9e6613cd528e99d27e0eb29bee4cf'
source=root/'source'
if not source.exists():
    temp=local/'source-recovery1';temp.mkdir(exist_ok=False)
    with tarfile.open(stage/'source-132861d.tar.gz','r:gz') as tar:
        for member in tar.getmembers():
            assert not member.issym() and not member.islnk()
        tar.extractall(temp,filter='data')
    shutil.copytree(temp,source)
    (root/'source-identity.json').write_text(json.dumps({'revision':'132861d9c2a93efb76dec0a8b4d0aafbdc50b3ff','git_archive_sha256':'e94a178fa51e71465455d72843ff2080a3b9e6613cd528e99d27e0eb29bee4cf','transfer':'pinned session Git resource and authorized SSH stdin, no worker GitHub dependency'}))
else:
    identity=json.loads((root/'source-identity.json').read_text())
    assert identity['git_archive_sha256']=='e94a178fa51e71465455d72843ff2080a3b9e6613cd528e99d27e0eb29bee4cf'
logs=local/'logs';logs.mkdir(exist_ok=True)
class PhaseFailure(Exception):pass
def run(args,label,timeout=120,env=None):
    with (logs/(label+'.stdout')).open('w') as out,(logs/(label+'.stderr')).open('w') as err:
        try:p=subprocess.run(args,stdout=out,stderr=err,text=True,timeout=timeout,env=env)
        except subprocess.TimeoutExpired:
            raise PhaseFailure(json.dumps({'phase':label,'error':'TimeoutExpired','timeout_seconds':timeout}))
    if p.returncode:
        lines=(logs/(label+'.stderr')).read_text(errors='replace').splitlines()
        selected=[x[:350] for x in lines if any(k in x for k in ['error:','fatal:','not found','Traceback','AssertionError','RuntimeError'])][-6:]
        raise PhaseFailure(json.dumps({'phase':label,'exit_code':p.returncode,'errors':selected}))
try:
    candidates=[pathlib.Path('/mnt/sfsturbo/tilexr/workspaces/hapi-dhp/installs/tilexr-sdk-2018be38c187'),pathlib.Path('/mnt/sfsturbo/tilexr/workspaces/c00996840/installs/tilexr-sdk'),pathlib.Path('/mnt/sfsturbo/tilexr/workspaces/admin/installs/tilexr-rx64p')]
    needed=['TileXRCommInitRankWithSharedQpDomain','TileXRGetCommArgsHost','TileXRGetUDMARegistryHost','TileXRCommHostAllGatherTimeout','TileXRCommInitRankMemoryDomainWithSize','TileXRUDMARegister']
    sdks=[];sdk=None
    for prefix in candidates:
        lib=prefix/'lib64/libtile-comm.so'
        if not lib.is_file():continue
        p=subprocess.run(['nm','-D',str(lib)],capture_output=True,text=True,timeout=30)
        symbols={s:any(s in x for x in p.stdout.splitlines()) for s in needed}
        headers=all((prefix/'include'/h).is_file() for h in ['tilexr/comm/api.h','tilexr/comm/udma/device/api.h'])
        sdks.append({'prefix':str(prefix),'symbols':symbols,'headers':headers,'sha256':hashlib.sha256(lib.read_bytes()).hexdigest()})
        if sdk is None and headers and all(symbols.values()):sdk=prefix
    (root/'sdk-candidates.json').write_text(json.dumps(sdks,indent=2))
    if sdk is None:raise PhaseFailure(json.dumps({'phase':'SDK-capabilities','candidates':sdks}))
    env=os.environ.copy();env['TILEXR_PREFIX']=str(sdk)
    build=local/'build';build.mkdir(exist_ok=True)
    command='source /usr/local/Ascend/cann-9.2.2/set_env.sh && bash '+shlex.quote(str(source/'tests/megamoe_pooled/run_full5_distributed.sh'))+' build '+shlex.quote(str(build))
    run(['bash','-lc',command],'device-build',420,env)
    run([sys.executable,str(stage/'make_continuous_bridge.py'),str(source),str(build)],'generate-adapter')
    sdk_include=sdk/'include';cann=pathlib.Path('/usr/local/Ascend/cann-9.2.2')
    command='source '+str(cann/'set_env.sh')+' && '+shlex.join(['g++','-std=c++20','-O2','-Wall','-Wextra','-Werror','-fPIC','-shared','-I'+str(source/'deep_gemm/include'),'-I'+str(source/'tests/megamoe_pooled'),'-I'+str(sdk_include),'-I'+str(cann/'include'),str(build/'continuous_bridge.cpp'),'-L'+str(sdk/'lib64'),'-ltile-comm','-L'+str(cann/'lib64'),'-lascendcl','-ldl','-Wl,-rpath,'+str(sdk/'lib64'),'-Wl,-rpath,'+str(cann/'lib64'),'-o',str(build/'continuous_bridge.so')])
    run(['bash','-lc',command],'adapter-build',90,env)
    target=root/'build';target.mkdir(exist_ok=True)
    for path in build.iterdir():
        if path.is_file():
            tmp=target/(path.name+'.part-recovery1');shutil.copy2(path,tmp);os.replace(tmp,target/path.name)
    shutil.copy2(stage/'perf_rank.py',root/'perf_rank.py')
    result={'status':'PASS','scope':'CPU-only exact public source deployment and uninstrumented device/continuous host adapter build','revision':'132861d9c2a93efb76dec0a8b4d0aafbdc50b3ff','root':str(root),'local_build':str(build),'tilexr_prefix':str(sdk),'toolkit':str(cann),'sdk_sha256':next(x['sha256'] for x in sdks if x['prefix']==str(sdk)),'binaries':{name:{'bytes':(target/name).stat().st_size,'sha256':hashlib.sha256((target/name).read_bytes()).hexdigest()} for name in ['full5_distributed.o','full5_distributed_host','continuous_bridge.so']},'device_module_changes':False,'npu_workload_started':False,'utc':time.time()}
except Exception as exc:
    result={'status':'FAIL','error_type':type(exc).__name__,'detail':str(exc)[:2500],'root':str(root),'logs':str(logs),'npu_workload_started':False}
(root/'build-result.json').write_text(json.dumps(result,indent=2))
print('__FULL5_BUILD__'+json.dumps(result),flush=True)
sys.exit(0 if result['status']=='PASS' else 1)
'''
ssh=Path('C:/Windows/System32/OpenSSH/ssh.exe');key=Path.home()/'.ssh/public_huabei3_fp8.pem'
assert ssh.is_file() and key.is_file()
args=[str(ssh),'-o','BatchMode=yes','-o','ConnectTimeout=10','-o','StrictHostKeyChecking=no','-o','UserKnownHostsFile=/dev/null','-i',str(key),'-p','32557','root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com',shlex.join(['python3','-c',remote,operator])]
with (saved/'ssh.stdout').open('wb') as out,(saved/'ssh.stderr').open('wb') as err:
    p=subprocess.run(args,input=buf.getvalue(),stdout=out,stderr=err,timeout=570)
records=[]
for line in (saved/'ssh.stdout').read_text(encoding='utf-8',errors='replace').splitlines():
    if '__FULL5_BUILD__' in line:records.append(json.loads(line.split('__FULL5_BUILD__',1)[1]))
result={'scope':'Recovery CPU-only deployment/build; original failure preserved','prior_errors':prior_errors,'ssh_exit':p.returncode,'records':records[-1:]}
(saved/'result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
print(json.dumps(result),flush=True)
raise SystemExit(p.returncode)
