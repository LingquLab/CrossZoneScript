"""Prepare an isolated candidate on .188; no device initialization or test."""
import hashlib,json,pathlib,shlex,subprocess,tempfile
from transport import find_ssh
SOURCE=r'''
import pathlib,sys,tarfile
r=pathlib.Path('/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1')
p=r/'fixed-compare-v4/candidate-runtime/lib/python3.11/site-packages/deep_ep'
with tarfile.open(fileobj=sys.stdout.buffer,mode='w|',dereference=True) as t:
 t.add(p,arcname='deep_ep')
 t.add(r/'fp8-exact-ids-v1/tests/elastic',arcname='tests/elastic')
'''
TARGET=r'''
import hashlib,json,os,pathlib,shlex,shutil,subprocess,sys,tarfile
root=pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host188-v2');assert not root.exists(),'Inspect existing preparation first';root.mkdir()
r={'status':'PREPARING','device_launch':False,'host':'90.90.93.188','revision':'a2c66dcc19e94bd90cab7e58776741c2324a740d','local_fix':'target peer rank x 1024-byte bias','cann':'/usr/local/Ascend/cann-9.2.T101','sdk':'/root/deepep-build-validation/frozen-A-sdk-host188-v1/shmem'}
receipt=root/'prepare-receipt.json'
try:
 archive=root/'candidate.tar';archive.write_bytes(sys.stdin.buffer.read());r['archive_sha256']=hashlib.sha256(archive.read_bytes()).hexdigest()
 donor=pathlib.Path('/root/deepep-build-validation/ep16-five-bench-f2d2240-host188-bs512-v1/baseline-runtime')
 runtime=root/'runtime';shutil.copytree(donor,runtime,symlinks=True)
 package=runtime/'lib/python3.11/site-packages/deep_ep'
 if package.is_symlink():package.unlink()
 else:shutil.rmtree(package)
 with tarfile.open(archive) as tar:
  tar.extractall(root/'payload',filter='data')
 shutil.move(root/'payload/deep_ep',package)
 header=package/'include/deep_ep/impls/ep/dispatch_ep16.hpp'
 assert hashlib.sha256(header.read_bytes()).hexdigest()=='dcbc78ba9de1a09100254e25039697a91cd3b8f5f163a2ed12e483702a3a58a8'
 test=root/'payload/tests/elastic/test_ep_low_latency.py'
 assert hashlib.sha256(test.read_bytes()).hexdigest()=='2e52ee10716210e06c5ce8ddb1ace4ebabd50db0c93e3402fb1bf409b9995560'
 env=dict(os.environ,TORCH_DEVICE_BACKEND_AUTOLOAD='0',SHMEM_ROOT=r['sdk'],ASCEND_HOME_PATH=r['cann'])
 command='source '+shlex.quote(r['cann']+'/set_env.sh')+' >/dev/null 2>&1\nexport LD_LIBRARY_PATH='+shlex.quote(r['sdk']+'/lib')+':${LD_LIBRARY_PATH:-}\n'+shlex.join([str(runtime/'bin/python'),'-c','import deep_ep, deep_ep._C; print("candidate_import_pass")'])
 p=subprocess.run(['bash','--noprofile','--norc','-c',command],env=env,capture_output=True,text=True,timeout=90)
 (root/'import.stdout.log').write_text(p.stdout);(root/'import.stderr.log').write_text(p.stderr)
 r.update(python=str(runtime/'bin/python'),test_script=str(test),import_rc=p.returncode)
 assert p.returncode==0,'Candidate native import failed: '+p.stderr[-700:]
 r['status']='PREPARED'
except Exception as e:r.update(status='PREPARATION_FAILED',error=str(e)[:900])
receipt.write_text(json.dumps(r,indent=2));print(json.dumps(r,separators=(',',':')))
'''
with tempfile.TemporaryFile() as archive:
 p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=SOURCE.encode(),stdout=archive,stderr=subprocess.PIPE,timeout=180)
 assert p.returncode==0,'Green-local package archive failed'
 assert archive.tell()<150*1024*1024,'Archive exceeds bounded preparation size'
 archive.seek(0)
 p=subprocess.run([*find_ssh('90.90.93.188'),'python3 -c '+shlex.quote(TARGET)],stdin=archive,capture_output=True,text=True,timeout=240)
 if p.returncode:raise RuntimeError(p.stderr[-700:])
 print(p.stdout.strip())
