import pathlib,subprocess,shlex,json,hashlib,tarfile,io
from transport import find_ssh
REV='755a14e5aa9877103588fc92c86f4799d9cd2c00'
cache=pathlib.Path.cwd()/'baseline-755a14e5';assert not cache.exists(),'Inspect previous preparation first';cache.mkdir()
repo=cache/'repo'
def git(args):
 p=subprocess.run(['git',*map(str,args)],capture_output=True,timeout=180)
 (cache/'git.stderr.log').write_bytes(p.stderr)
 assert p.returncode==0,'Bridge source fetch failed; saved log preserved'
 return p.stdout
 git_unused=None
git(['clone','--no-checkout','--depth','1','https://github.com/lueelu/DeepEP.git',repo])
git(['-C',repo,'config','core.autocrlf','false']);git(['-C',repo,'fetch','--depth','1','origin',REV]);git(['-C',repo,'checkout','--detach',REV])
assert git(['-C',repo,'rev-parse','HEAD']).decode().strip()==REV
payload=git(['-C',repo,'archive','--format=tar',REV]);archive=cache/'source.tar.gz'
with tarfile.open(archive,'w:gz') as out:
 with tarfile.open(fileobj=io.BytesIO(payload)) as inp:
  for m in inp:out.addfile(m,inp.extractfile(m) if m.isfile() else None)
 out.add(repo/'.git',arcname='.git')
SHA=hashlib.sha256(archive.read_bytes()).hexdigest()
REMOTE=r'''
import pathlib,json,subprocess,shlex,hashlib,tarfile,sys,shutil,zipfile,os,signal
root=pathlib.Path('/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1');assert not root.exists(),'Inspect existing comparison root';root.mkdir()
state={'status':'PREPARING','baseline_revision':REV,'candidate_revision':'a2c66dcc19e94bd90cab7e58776741c2324a740d','device_launch':False}
def save():(root/'prepare-receipt.json').write_text(json.dumps(state,indent=2))
save()
try:
 data=sys.stdin.buffer.read();assert hashlib.sha256(data).hexdigest()==SHA
 arc=root/'baseline-source.tar.gz';arc.write_bytes(data);source=root/'baseline-source';source.mkdir()
 with tarfile.open(arc) as tar:tar.extractall(source,filter='data')
 existing=pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host184-v1');old=existing/'ll-st-bs32-m256-clock-v1';cfg=json.loads((old/'prepare-receipt.json').read_text())
 for name,rev in [('deep_jit','65f513952b8771408a19202f65e36398522db6db'),('fmt','40626af88bd7df9a5fb80be7b25ac85b122d6c21')]:
  origin=existing/'source-v2/third-party'/name
  assert subprocess.check_output(['git','-C',str(origin),'rev-parse','HEAD'],text=True).strip()==rev
  shutil.copytree(origin,source/'third-party'/name,dirs_exist_ok=True,symlinks=True)
 py=cfg['python'];cann=cfg['cann'];sdk=cfg['sdk']
 prefix='set -e\nsource '+shlex.quote(cann+'/set_env.sh')+' >/dev/null 2>&1\n'
 env={'ASCEND_HOME_PATH':cann,'SHMEM_ROOT':sdk,'DEEPEP_NPU_ARCH':'Ascend950','TORCH_DEVICE_BACKEND_AUTOLOAD':'0','CMAKE_BUILD_PARALLEL_LEVEL':'2','MAX_JOBS':'2','DEEPEP_BUILD_MEGAMOE':'OFF','DEEPEP_BUILD_EP_GMM_FUSED':'OFF','LDFLAGS':'-L'+cann+'/lib64','PIP_NO_INDEX':'1','PIP_DISABLE_PIP_VERSION_CHECK':'1'}
 for k,v in env.items():prefix+='export '+k+'='+shlex.quote(v)+'\n'
 wheels=root/'wheels';wheels.mkdir();state['phase']='baseline-wheel';save()
 with (root/'build.stdout.log').open('w') as out,(root/'build.stderr.log').open('w') as err:
  p=subprocess.Popen(['bash','--noprofile','--norc','-c',prefix+shlex.join([py,'-m','pip','wheel','--no-deps','--no-build-isolation','--no-cache-dir','--wheel-dir',str(wheels),'.'])],cwd=source,stdout=out,stderr=err,start_new_session=True)
  try:rc=p.wait(timeout=2100)
  except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait();raise RuntimeError('Baseline build timed out')
 assert rc==0,'Baseline build failed: '+(root/'build.stderr.log').read_text(errors='replace')[-1400:]
 wheel=list(wheels.glob('*.whl'));assert len(wheel)==1
 runtime=root/'baseline-runtime';shutil.copytree(old/'runtime',runtime,symlinks=True)
 pure=runtime/'lib/python3.11/site-packages';shutil.rmtree(pure/'deep_ep')
 with zipfile.ZipFile(wheel[0]) as z:z.extractall(pure)
 state.update(status='PREPARED',phase='complete',baseline_python=str(runtime/'bin/python'),candidate_python=py,test_script=str(source/'tests/elastic/test_ep_low_latency.py'),cann=cann,sdk=sdk,wheel_sha256=hashlib.sha256(wheel[0].read_bytes()).hexdigest(),test_script_sha256=hashlib.sha256((source/'tests/elastic/test_ep_low_latency.py').read_bytes()).hexdigest(),capacity=512,batches=[128,256,512],dependency_installations=0)
 assert subprocess.check_output(['git','-C',str(source),'rev-parse','HEAD'],text=True).strip()==REV
except Exception as e:state.update(status='FAIL',error=str(e)[:1800])
save();print(json.dumps(state,separators=(',',':')))
raise SystemExit(0 if state['status']=='PREPARED' else 1)
'''
code='REV='+repr(REV)+'\nSHA='+repr(SHA)+'\n'+REMOTE
with archive.open('rb') as inp:p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -c '+shlex.quote(code)],stdin=inp,capture_output=True,timeout=2400)
(cache/'prepare.stdout.log').write_bytes(p.stdout);(cache/'prepare.stderr.log').write_bytes(p.stderr)
if p.returncode:raise RuntimeError('Compare preparation failed: '+p.stdout.decode(errors='replace')[-2200:]+p.stderr.decode(errors='replace')[-700:])
print(p.stdout.decode().strip())
