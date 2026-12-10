"""Copy the verified P2 package and its SDK within green; no device initialization."""
import pathlib,shlex,subprocess,tempfile
from transport import find_ssh

SOURCE=r'''
import hashlib,importlib.util,json,pathlib,sys,tarfile
import pytest
root=pathlib.Path('/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1')
cfg=json.loads((root/'prepare-receipt.json').read_text())
package=root/'p2-stage-submit512-v1/candidate-runtime/lib/python3.11/site-packages/deep_ep'
expected={'impls/ep/dispatch_ep16.hpp':'acd42fce60f1483f01fad30fb42bbdc1770a23358609c9b3bc5695267fe8e3cb','layout/ep/ep16_hybrid.hpp':'4f877583484263f8b24eeb253b2298c8a3fd76199152c8b26ae8604175ee4ef8'}
for name,digest in expected.items():assert hashlib.sha256((package/'include/deep_ep'/name).read_bytes()).hexdigest()==digest
roots={name.split('.')[0] for name,m in list(sys.modules.items()) if getattr(m,'__file__',None) and 'site-packages' in str(m.__file__)}
assert 'pytest' in roots and '_pytest' in roots
with tarfile.open(fileobj=sys.stdout.buffer,mode='w|gz',dereference=True) as tar:
 tar.add(package,arcname='deep_ep')
 tar.add(root/'fp8-exact-ids-v1/tests/elastic',arcname='tests/elastic')
 tar.add('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host184-v1/ll-st-bs32-m256-clock-v1/test-command-attempt9.json',arcname='command.json')
 sdk=pathlib.Path(cfg['sdk'])
 for name in ('include','lib','src','deepep-sdk.json'):
  p=sdk/name
  if p.exists():tar.add(p,arcname='sdk/'+name)
 for name in sorted(roots):
  spec=importlib.util.find_spec(name)
  if not spec or not spec.origin or 'site-packages' not in spec.origin:continue
  p=pathlib.Path(spec.origin)
  if p.name=='__init__.py':p=p.parent
  tar.add(p,arcname='test-deps/'+p.name)
'''
TARGET=r'''
import hashlib,json,os,pathlib,shlex,shutil,subprocess,sys,tarfile
root=pathlib.Path('/root/deepep-build-validation/ep16-p2-ac81daf-host79-v1')
assert not root.exists(),'Inspect existing preparation before retry'
root.mkdir()
r={'status':'PREPARING','host':'90.90.93.79','device_launch':False,'revision':'ac81daf2dc25e6e080567f598b1515fd6b9c043f','cann':'/usr/local/Ascend/cann-9.3.0','source_dirty':True}
try:
 archive=root/'payload.tar.gz'
 with archive.open('wb') as out:shutil.copyfileobj(sys.stdin.buffer,out)
 assert archive.stat().st_size<250*1024*1024
 r['archive_sha256']=hashlib.sha256(archive.read_bytes()).hexdigest()
 with tarfile.open(archive) as tar:tar.extractall(root/'payload',filter='data')
 donor=pathlib.Path('/root/deepep-build-validation/ep16-five-bench-f2d2240-host79-bs256-v1/baseline-runtime')
 runtime=root/'runtime'
 shutil.copytree(donor,runtime,symlinks=True)
 site=runtime/'lib/python3.11/site-packages'
 package=site/'deep_ep'
 if package.is_symlink():package.unlink()
 elif package.exists():shutil.rmtree(package)
 shutil.move(root/'payload/deep_ep',package)
 expected={'impls/ep/dispatch_ep16.hpp':'acd42fce60f1483f01fad30fb42bbdc1770a23358609c9b3bc5695267fe8e3cb','layout/ep/ep16_hybrid.hpp':'4f877583484263f8b24eeb253b2298c8a3fd76199152c8b26ae8604175ee4ef8'}
 for name,digest in expected.items():assert hashlib.sha256((package/'include/deep_ep'/name).read_bytes()).hexdigest()==digest
 test=root/'payload/tests/elastic/test_ep_low_latency.py'
 assert hashlib.sha256(test.read_bytes()).hexdigest()=='2e52ee10716210e06c5ce8ddb1ace4ebabd50db0c93e3402fb1bf409b9995560'
 sdk=root/'payload/sdk'
 assert (sdk/'deepep-sdk.json').is_file()
 for name in ('libshmem.so','libshmem_utils.so'):
  assert hashlib.sha256((sdk/'lib'/name).read_bytes()).digest()==hashlib.sha256((package/'.libs'/name).read_bytes()).digest(), 'SDK differs from native bundle'
 python=str(runtime/'bin/python')
 probe='import importlib.util,json,pathlib;print(json.dumps([str(pathlib.Path(importlib.util.find_spec(x).origin).parent/"lib") for x in ("torch","torch_npu")]))'
 q=subprocess.run([python,'-c',probe],capture_output=True,text=True,timeout=30)
 assert q.returncode==0,'Python library discovery failed: '+q.stderr[-500:]
 libraries=json.loads(q.stdout)
 code='import pytest,torch,torch_npu,deep_ep;from deep_ep._native import require_native;n=require_native("preflight");assert n.low_latency_clock_wait_schema==2 and n.low_latency_clock_wait_record_stride_bytes==128 and n.low_latency_clock_wait_arg_bytes==40;assert deep_ep.__file__.startswith('+repr(str(site))+');print("import_and_clock_abi_pass")'
 prefix='set -e\nsource '+shlex.quote(r['cann']+'/set_env.sh')+' >/dev/null 2>&1\nunset LD_PRELOAD\nexport TORCH_DEVICE_BACKEND_AUTOLOAD=0\nexport PYTHONPATH='+shlex.quote(str(root/'payload/test-deps')+':'+str(site))+'\nexport LD_LIBRARY_PATH='+shlex.quote(':'.join(libraries))+':${LD_LIBRARY_PATH:-}\n'
 q=subprocess.run(['bash','--noprofile','--norc','-c',prefix+shlex.join([python,'-c',code])],capture_output=True,text=True,timeout=90)
 (root/'import.stdout.log').write_text(q.stdout);(root/'import.stderr.log').write_text(q.stderr)
 assert q.returncode==0,'Native preflight failed: '+q.stderr[-1000:]
 r.update(status='PREPARED',python=python,sdk=str(sdk),test_script=str(test),test_script_sha256=hashlib.sha256(test.read_bytes()).hexdigest(),headers_sha256=expected,library_paths=libraries,test_deps=str(root/'payload/test-deps'))
except Exception as exc:r.update(status='PREPARATION_FAILED',error=str(exc)[-1200:])
(root/'prepare-receipt.json').write_text(json.dumps(r,indent=2))
print(json.dumps(r,separators=(',',':')))
if r['status']!='PREPARED':sys.exit(1)
'''
with tempfile.TemporaryFile() as archive:
 source_python='/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1/p0-source-sync512-v1/candidate-runtime/bin/python'
 p=subprocess.run([*find_ssh('90.90.93.184'),source_python+' -'],input=SOURCE.encode(),stdout=archive,stderr=subprocess.PIPE,timeout=240)
 assert p.returncode==0,'Source archive failed: '+p.stderr.decode(errors='replace')[-500:]
 assert archive.tell()<250*1024*1024,'Archive exceeds preparation limit'
 archive.seek(0)
 p=subprocess.run([*find_ssh('90.90.93.79'),'python3 -c '+shlex.quote(TARGET)],stdin=archive,capture_output=True,text=True,timeout=360)
 print(p.stdout.strip())
 if p.returncode:raise RuntimeError('Preparation failed; preserve receipt: '+(p.stdout+p.stderr)[-1400:])
