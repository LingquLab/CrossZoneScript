"""Green-internal source-only preparation and native host81 baseline build."""
import pathlib,runpy,subprocess,json,shlex,hashlib
STATE=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829')
PACK=r'''
import pathlib,tarfile,io,sys,subprocess,json
p=pathlib.Path('/root/deepep-build-validation/cann93-native-opt-three-b60180fa95c0/807/source')
assert subprocess.check_output(['git','-C',str(p),'rev-parse','HEAD'],text=True).strip()=='807f9349393606511390db7a35f004517ab34116'
sdk=pathlib.Path('/root/deepep-build-validation/cann93-all-source-5ce4548d/source/third-party/shmem')
b=io.BytesIO()
with tarfile.open(fileobj=b,mode='w:gz') as t:
 for f in p.rglob('*'):
  rel=f.relative_to(p)
  if f.is_file() and not f.is_symlink() and not any(x in ['build','install','__pycache__'] for x in rel.parts) and f.suffix not in ['.so','.o','.a','.whl','.pyc']:t.add(f,arcname='source/'+str(rel),recursive=False)
 for f in (sdk/'3rdparty/json').rglob('*'):
  if f.is_file() and not f.is_symlink() and '.git' not in f.relative_to(sdk/'3rdparty/json').parts:t.add(f,arcname='source/third-party/shmem/3rdparty/json/'+str(f.relative_to(sdk/'3rdparty/json')),recursive=False)
 manifest=sdk/'install/shmem/deepep-sdk.json';t.add(manifest,arcname='sdk-reference.json')
assert b.tell()<200000000
sys.stdout.buffer.write(b.getvalue())
'''
REMOTE=r'''
import pathlib,sys,hashlib,tarfile,io,subprocess,json,os
r=pathlib.Path('/root/deepep-build-validation/baseline807-host81-6473-v1');r.mkdir(parents=True,exist_ok=False)
b=sys.stdin.buffer.read();assert hashlib.sha256(b).hexdigest()==SHA
with tarfile.open(fileobj=io.BytesIO(b),mode='r:gz') as t:
 for m in t.getmembers():assert m.isfile() and not pathlib.PurePosixPath(m.name).is_absolute() and '..' not in pathlib.PurePosixPath(m.name).parts
 t.extractall(r,filter='data')
s=r/'source';sdk=s/'third-party/shmem';py='/home/test_d_c_tyf/DeepEP-LL/.venv-ll-rdma/bin/python'
for p,rev in [(s,'807f9349393606511390db7a35f004517ab34116'),(sdk,'b41a8fa560b03ddfd9001052cd6002c6a28de809')]:assert subprocess.check_output(['git','-C',str(p),'rev-parse','HEAD'],text=True).strip()==rev
assert hashlib.sha256((s/'tests/elastic/test_ep_low_latency.py').read_bytes()).hexdigest()=='9e526dc5e2ae84e46520bfb45ba880e83ba8359cde8a86c54273beaa7143e482'
status={'status':'PREPARING','root':str(r),'device_launch':False,'source_sha256':SHA}
def save(): (r/'build-result.json').write_text(json.dumps(status))
def run(phase,body,timeout):
 status['phase']=phase;save()
 script='set -eo pipefail\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\nulimit -Sn 65536\n'+body
 with (r/(phase+'.log')).open('wb') as f:p=subprocess.run(['bash','-c',script],stdout=f,stderr=subprocess.STDOUT,timeout=timeout)
 assert p.returncode==0,phase+' failed'
try:
 run('shmem-build','cmake -S '+str(sdk)+' -B '+str(sdk/'build')+' -DSOC_TYPE=Ascend950 -DACLSHMEM_RDMA_SUPPORT=ON -DACLSHMEM_RDMA_BACKEND=HNS_1825 -DACLSHMEM_HCCS_SIO_LINK=OFF -DACLSHMEM_MULTI_LINK_SUPPORT=OFF -DACLSHMEM_SIMT_SUPPORT=OFF -DCMAKE_BUILD_TYPE=RELEASE -DCMAKE_CXX_COMPILER=/usr/local/Ascend/cann-9.3.0/bin/bisheng -DCMAKE_INSTALL_PREFIX='+str(sdk/'install')+'\ncmake --build '+str(sdk/'build')+' -j8\ncmake --install '+str(sdk/'build')+'\n',1800)
 manifest=json.loads((r/'sdk-reference.json').read_text());installed=sdk/'install/shmem'
 for name,digest in manifest['sha256'].items():
  p=installed/name
  if not name.startswith('lib/'):
   assert p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest()==digest,name
 manifest['sha256']['lib/libshmem.so']=hashlib.sha256((installed/'lib/libshmem.so').read_bytes()).hexdigest()
 (installed/'deepep-sdk.json').write_text(json.dumps(manifest))
 env='export SHMEM_ROOT='+str(installed)+'\nexport LD_LIBRARY_PATH='+str(installed/'lib')+':${LD_LIBRARY_PATH:-}\nexport EP_JIT_CACHE_DIR='+str(r/'jit-cache')+'\n'
 (r/'jit-cache').mkdir();(r/'wheels').mkdir()
 run('native-wheel',env+'cd '+str(s)+'\n'+py+' -m pip wheel --no-deps --no-build-isolation --no-cache-dir --wheel-dir '+str(r/'wheels')+' .\n',1800)
 wheels=list((r/'wheels').glob('*.whl'));assert len(wheels)==1
 run('runtime-install',env+py+' -m venv --system-site-packages '+str(r/'runtime')+'\n'+str(r/'runtime/bin/python')+' -m pip install --no-index --no-deps --ignore-installed '+str(wheels[0])+'\n',180)
 run('cpu-import',env+'cd '+str(r)+'\n'+str(r/'runtime/bin/python')+' -c "import torch,torch_npu,deep_ep; assert not torch.npu.is_initialized(); print(\'CPU_IMPORT_PASS\')"\n',90)
 status.update(status='BASELINE807_CPU_BUILD_PASS',wheel_sha256=hashlib.sha256(wheels[0].read_bytes()).hexdigest(),python=str(r/'runtime/bin/python'),SHMEM_ROOT=str(installed),revision='807f9349393606511390db7a35f004517ab34116')
except Exception as e:status.update(status='BUILD_FAILED',error=type(e).__name__+': '+str(e)[:300])
save();print(json.dumps(status));sys.exit(0 if status['status']=='BASELINE807_CPU_BUILD_PASS' else 1)
'''
def main():
 m=runpy.run_path(str(STATE/'productfa10-performance-driver.py'));pre=list(m['PRE'])+['-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 p=pathlib.Path('baseline81-source-receipt.json')
 with p.open('x') as f:json.dump({'status':'CLAIMED'},f)
 r=subprocess.run(pre+['root@90.90.93.86','python3 -c '+shlex.quote(PACK)],capture_output=True,timeout=180);assert r.returncode==0
 b=r.stdout;sha=hashlib.sha256(b).hexdigest();pathlib.Path('baseline81-source-only.tar.gz').write_bytes(b)
 code='SHA='+repr(sha)+'\n'+REMOTE
 r=subprocess.run(pre+['root@90.90.93.81','python3 -c '+shlex.quote(code)],input=b,capture_output=True,timeout=4100)
 pathlib.Path('baseline81-build-output.log').write_bytes(r.stdout+r.stderr)
 if r.stdout:print(r.stdout.decode('utf-8').strip().splitlines()[-1])
 assert r.returncode==0,'host81 build failed; inspect saved receipt before retry'
if __name__=='__main__':main()
