"""Deploy the isolated merge commit and compile it with installed CANN9.2.2; no NPU launch."""
import json, os, shlex, subprocess, sys, tempfile
from pathlib import Path
import transfer_source

REV='9342d6dac601b000d0c1caebe97956cceb17c0bf'
ARCHIVE_SHA='f06f8dd71d43fb300abf64bc347e08e0f926e5eeadf633e9490f1052a05fabb5'
MANIFEST_SHA='8fc984128b5fea817c616cc8db588754e11e1bb175b8ef27aa645695e3fb3214'

REMOTE=r'''
import hashlib,json,os,pathlib,re,shutil,signal,subprocess,sys,tarfile,tempfile
JOB='ma-job-4a055577-8d4d-4c2e-a34c-d063605b2f9b'
REV='9342d6dac601b000d0c1caebe97956cceb17c0bf'
assert os.environ.get('MA_JOB_NAME')==JOB and os.environ.get('VC_TASK_INDEX')=='0'
root=pathlib.Path('/tmp/tilexr/hapi-dhp')/JOB/'cann922-9342d6d'
root.mkdir(parents=True,exist_ok=True)
test=pathlib.Path('/mnt/sfsturbo/tilexr/workspaces/hapi-dhp/runs/20261221_174718_'+JOB)/'cann922-9342d6d'
logs=root/'logs';logs.mkdir(exist_ok=True)
results=test/'nodes/worker-0/results';results.mkdir(parents=True,exist_ok=True)
source=pathlib.Path('/mnt/sfsturbo/tilexr/workspaces/hapi-dhp/repos/DeepGEMM-Ascend-cann922-9342d6d')
sdk=pathlib.Path('/usr/local/Ascend/cann-9.2.2')
tilexr=pathlib.Path('/mnt/sfsturbo/tilexr/workspaces/hapi-dhp/installs/tilexr-sdk-2018be38c187')
build=root/'build/pooled_full5'
report={'revision':REV,'branch':'codex/megamoe-pooled-cann922-integration','sdk':str(sdk),'source':str(source),'build_dir':str(build),'npu_started':False,'steps':[]}
def sha(p):
 h=hashlib.sha256()
 with pathlib.Path(p).open('rb') as f:
  for b in iter(lambda:f.read(4*1024*1024),b''):h.update(b)
 return h.hexdigest()
def command(label,argv,env,timeout=900,discard=False):
 log=logs/(label+'.log')
 with log.open('wb') as out:
  p=subprocess.Popen(argv,cwd=source,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL if discard else out,stderr=out,start_new_session=True)
  try:code=p.wait(timeout=timeout)
  except subprocess.TimeoutExpired:
   os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=5)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait(timeout=5)
   raise TimeoutError(label+' deadline reached')
 report['steps'].append({'step':label,'exit':code,'log':str(log)})
 return code
try:
 archive=root/'candidate.tar'
 with archive.open('wb') as out:
  h=hashlib.sha256();size=0
  for b in iter(lambda:sys.stdin.buffer.read(1024*1024),b''):
   size+=len(b);assert size<=32*1024**2;h.update(b);out.write(b)
 assert size==12472320 and h.hexdigest()=='f06f8dd71d43fb300abf64bc347e08e0f926e5eeadf633e9490f1052a05fabb5'
 manifestfile=test/'source_manifest.json'
 if not source.exists():
  staging=pathlib.Path(tempfile.mkdtemp(prefix='.cann922-',dir=source.parent))
  files=[]
  with tarfile.open(archive,'r:') as tf:
   assert tf.pax_headers['comment']==REV
   for member in tf:
    name=pathlib.PurePosixPath(member.name);assert not name.is_absolute() and '..' not in name.parts and member.isfile()
    p=staging.joinpath(*name.parts);p.parent.mkdir(parents=True,exist_ok=True)
    with tf.extractfile(member) as src,p.open('xb') as out:shutil.copyfileobj(src,out)
    p.chmod(0o755 if member.mode&0o111 else 0o644)
    files.append({'path':str(name),'sha256':sha(p)})
  assert len(files)==432
  staging.rename(source);manifestfile.write_text(json.dumps({'revision':REV,'files':files},indent=2)+'\n')
 manifest=json.loads(manifestfile.read_text());assert manifest['revision']==REV
 assert all(sha(source/f['path'])==f['sha256'] for f in manifest['files'])
 version=sdk/'version.info';assert version.is_file()
 fields=version.read_text(errors='replace');assert re.search(r'(?im)^Version\s*=\s*9\.2\.2\s*$',fields)
 report['cann_version']='9.2.2'
 env=dict(os.environ)
 for key in ['PATH','LD_LIBRARY_PATH','CPATH','CPLUS_INCLUDE_PATH','C_INCLUDE_PATH','LIBRARY_PATH']:
  env[key]=':'.join(x for x in env.get(key,'').split(':') if x and '/cann-9.3' not in x and '/cann930' not in x and '/ascend-toolkit/' not in x)
 headers=[sdk/'aarch64-linux/asc/include',sdk/'aarch64-linux/asc',sdk/'aarch64-linux/asc/include/interface',sdk/'include']
 inc=':'.join(str(p) for p in headers if p.is_dir())
 env.update(ASCEND_HOME_PATH=str(sdk),ASCEND_OPP_PATH=str(sdk/'opp'),TILEXR_PREFIX=str(tilexr),CXX='/usr/bin/g++',CPATH=inc,CPLUS_INCLUDE_PATH=inc,
            LD_LIBRARY_PATH=':'.join([str(sdk/'lib64'),str(tilexr/'lib64'),'/usr/local/Ascend/driver/lib64/common','/usr/local/Ascend/driver/lib64/driver',env.get('LD_LIBRARY_PATH','')]),
            PATH=str(sdk/'bin')+':'+env['PATH'],PYTHONPYCACHEPREFIX=str(root/'pycache'),ASCEND_CACHE_PATH=str(root/'jit_cache'),
            COMBINE_WQE_BATCH='32',COMBINE_R3='1',COMBINE_M2='0',TILEXR_TEST_RUN_ID='cann922-9342d6d-build0')
 env.pop('COMBINE_SLICE_CHANNELS',None)
 (test/'build-env.json').write_text(json.dumps({k:env[k] for k in ['ASCEND_HOME_PATH','ASCEND_OPP_PATH','TILEXR_PREFIX','CXX','CPATH','CPLUS_INCLUDE_PATH','LD_LIBRARY_PATH','PATH','PYTHONPYCACHEPREFIX','ASCEND_CACHE_PATH','COMBINE_WQE_BATCH','COMBINE_R3','COMBINE_M2']},indent=2)+'\n')
 assert command('compiler_version',[str(sdk/'bin/bisheng'),'--version'],env,20)==0
 report['compiler_version']=(logs/'compiler_version.log').read_text(errors='replace').splitlines()[0][:180]
 assert command('launcher_cpu',['bash','tests/megamoe_pooled/run_full5_distributed.sh','cpu'],env,60)==0
 flags=[str(sdk/'bin/bisheng'),'-O2','--npu-arch=dav-3510','--cce-aicore-only','-mllvm','-enable-hiipu-vf-loop-unroll','-mllvm','-cce-aicore-dcpreload-args=false','-Wno-deprecated-declarations','-std=c++20','-Ideep_gemm/include','-I'+str(tilexr/'include'),'-I'+str(sdk/'aarch64-linux/asc/include/adv_api'),'-DDEEP_GEMM_COMBINE_WQE_BATCH=32','-DDEEP_GEMM_COMBINE_R3=1','-DDEEP_GEMM_COMBINE_M2=0','-E']
 for name in ['full5_stage4_npu.asc','full5_profiled_npu.asc','combine_clock.asc']:
  assert command('preprocess_'+name,flags+['tests/megamoe_pooled/'+name],dict(env,CCC_OVERRIDE_OPTIONS='+-U__cpp_concepts'),90,True)==0,'9.2.2 preprocessing failed: '+name
 assert command('native_build',['bash','tests/megamoe_pooled/run_full5_distributed.sh','build',str(build)],env)==0,'Native9.2.2 build failed'
 assert command('host_ldd',['ldd',str(build/'full5_distributed_host')],env,20)==0
 ldd=(logs/'host_ldd.log').read_text(errors='replace');assert 'not found' not in ldd and '/cann-9.3' not in ldd
 assert all(sha(source/f['path'])==f['sha256'] for f in manifest['files'])
 report['artifacts']=[{'name':name,'sha256':sha(build/name),'bytes':(build/name).stat().st_size} for name in ['full5_distributed.o','full5_distributed_profiled.o','full5_distributed_host']]
 report.update(status='COMPILE_PASS',baseline_unchanged=True)
except Exception as error:
 report.update(status='COMPILE_FAILED',error_type=type(error).__name__,error=str(error)[:250],compiler_errors=[])
 for step in report['steps']:
  if step['exit']:
   lines=pathlib.Path(step['log']).read_text(errors='replace').splitlines()
   report['compiler_errors']=[s[:220] for s in lines if re.search(r'(?i)(fatal error:|error:|unknown|unsupported|unrecognized|undefined reference)',s)][:4]
finally:
 (results/'build_result.json').write_text(json.dumps(report,indent=2)+'\n')
 shared=test/'nodes/worker-0/logs';shared.mkdir(parents=True,exist_ok=True)
 for log in logs.glob('*.log'):shutil.copy2(log,shared/log.name)
brief={k:report[k] for k in ['status','revision','branch','sdk','cann_version','compiler_version','build_dir','baseline_unchanged','artifacts','error','compiler_errors','npu_started'] if k in report}
print(json.dumps(brief,separators=(',',':')))
raise SystemExit(0 if report['status']=='COMPILE_PASS' else 1)
'''

def main():
    transfer_source.REV=REV
    transfer_source.ARCHIVE_SHA=ARCHIVE_SHA
    transfer_source.MANIFEST_SHA=MANIFEST_SHA
    transfer_source.EXPECTED_FILES=432
    logs=Path.cwd()/'cann922-candidate';logs.mkdir(exist_ok=True)
    ssh=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    gateway=[str(ssh),'-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','ConnectTimeout=10','-o','StrictHostKeyChecking=accept-new','-i','C:/Users/d00943142/.ssh/public_huabei3_fp8.pem','-p','31139','root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com']
    try:
        probe=subprocess.run(gateway+['hostname'],input='',capture_output=True,text=True,timeout=25)
        if probe.returncode or 'hyperinstance-fkkcr-00008' not in probe.stdout.splitlines():
            print(json.dumps({'status':'BLOCKED','stage':'gateway_ssh','ssh_exit':probe.returncode,'error':probe.stderr[-250:],'npu_started':False}),file=sys.stderr)
            return 1
    except subprocess.TimeoutExpired:
        print(json.dumps({'status':'BLOCKED','stage':'gateway_ssh','error':'SSH hostname command timed out after 25s','npu_started':False}),file=sys.stderr)
        return 1
    env=dict(os.environ,GIT_TERMINAL_PROMPT='0',GCM_INTERACTIVE='Never')
    with tempfile.TemporaryDirectory(prefix='cann922-merge-') as tmp:
        repo=Path(tmp)/'repo'
        for index,cmd in enumerate([['git','init','--quiet',str(repo)],['git','-C',str(repo),'remote','add','origin','https://github.com/LingquLab/DeepGEMM-Ascend.git'],['git','-C',str(repo),'fetch','--depth','1','origin',REV]]):
            with (logs/f'git-{index}.log').open('wb') as out:p=subprocess.run(cmd,env=env,stdout=out,stderr=subprocess.STDOUT,timeout=160)
            assert p.returncode==0,'Windows candidate fetch failed; see saved log'
        archive=Path(tmp)/'candidate.tar';transfer_source.canonical_archive(repo,archive,env)
        args=gateway+['python3 -c '+shlex.quote(REMOTE)]
        try:
            with archive.open('rb') as data:p=subprocess.run(args,stdin=data,capture_output=True,text=True,timeout=1350)
        except subprocess.TimeoutExpired:
            print(json.dumps({'status':'UNKNOWN','stage':'candidate_compile','error':'SSH remote deadline reached; inspect retained build evidence','npu_started':False}),file=sys.stderr)
            return 1
        (logs/'stdout.log').write_text(p.stdout,encoding='utf-8');(logs/'stderr.log').write_text(p.stderr,encoding='utf-8')
        for line in p.stdout.splitlines():
            if line.startswith('{'):
                print(line)
                if p.returncode:print(line[:2500],file=sys.stderr)
        if p.returncode and not any(s.startswith('{') for s in p.stdout.splitlines()):print(p.stderr[-600:],file=sys.stderr)
        return p.returncode

if __name__=='__main__':raise SystemExit(main())
