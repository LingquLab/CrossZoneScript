"""Build a private patched SDK. No device launch or shared SDK mutation."""
import base64
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import time

cfg=json.loads(sys.argv[1])
root=Path('/root/deepep-build-validation/ep16-compact11-sdk-4e32ddc-host81-v1')
assert not root.exists(), 'Private SDK attempt exists; inspect saved evidence without replay'
root.mkdir()
receipt=root/'receipt.json'
state=dict(status='BUILDING',host='90.90.93.81',root=str(root),device_launch=False,system_configuration_modified=False,checks=[])
def save(): receipt.write_text(json.dumps(state,indent=2))
def run(label,args,cwd=None,env=None,timeout=1800):
 state['phase']=label;save();log=root/(label+'.log');start=time.monotonic()
 with log.open('wb') as out:
  q=subprocess.run(args,cwd=cwd,env=env,stdout=out,stderr=subprocess.STDOUT,timeout=timeout)
 row=dict(check=label,exit_code=q.returncode,seconds=round(time.monotonic()-start,1));state['checks'].append(row)
 if q.returncode:
  lines=log.read_text(errors='replace').splitlines()
  row['first_errors']=[x[:300] for x in lines if any(v in x.lower() for v in ('error:', 'error at','runtimeerror:', 'fatal error','not found','no such file'))][:6]
  save();raise RuntimeError(label+' failed')
 save()
try:
 donor=Path('/root/deepep-build-validation/baseline807-host81-6473-v1/source/third-party/shmem')
 revision='b41a8fa560b03ddfd9001052cd6002c6a28de809'
 assert subprocess.check_output(['git','-C',str(donor),'rev-parse','HEAD'],text=True).strip()==revision
 assert not subprocess.check_output(['git','-C',str(donor),'status','--porcelain','--untracked-files=no'],text=True).strip()
 project=root/'project';(project/'third-party').mkdir(parents=True)
 source=project/'third-party/shmem'
 run('clone',['git','clone','--quiet','--no-hardlinks',str(donor),str(source)],timeout=120)
 run('checkout',['git','checkout','--detach',revision],cwd=source,timeout=30)
 payload=base64.b64decode(cfg['patch_base64']);patch=root/'compact11.patch';patch.write_bytes(payload)
 state['source_revision']=revision;state['patch_sha256']=hashlib.sha256(payload).hexdigest()
 run('patch-check',['git','apply','--check',str(patch)],cwd=source,timeout=30)
 run('patch-apply',['git','apply',str(patch)],cwd=source,timeout=30)
 run('cpu-contract',['python3','tests/host_contract/test_udma_peer_qp_masks.py'],cwd=source,timeout=60)
 cache=donor/'3rdparty/json'
 assert (cache/'single_include/nlohmann/json.hpp').is_file()
 shutil.copytree(cache,source/'3rdparty/json',dirs_exist_ok=True)
 harness=Path('/root/deepep-build-validation/ep16-five-bench-f2d2240-host81-bs128-v1/wave-source')
 (project/'scripts').mkdir()
 for name in ('build_shmem.py','record_shmem_sdk.py'):
  shutil.copy2(harness/'scripts'/name,project/'scripts'/name)
 for name in ('dependencies.lock.json','build_support.py'):
  shutil.copy2(harness/name,project/name)
 # Only this private build's lock records the patched public header contract.
 # Source revision and patch fingerprint remain separate in the SDK manifest.
 lock_path=project/'dependencies.lock.json';lock=json.loads(lock_path.read_text())
 for relative in lock['shmem']['header_sha256_lf']:
  data=(source/'include'/relative).read_bytes().replace(b'\r\n',b'\n')
  lock['shmem']['header_sha256_lf'][relative]=hashlib.sha256(data).hexdigest()
 lock_path.write_text(json.dumps(lock,indent=2))
 state['private_lock_sha256']=hashlib.sha256(lock_path.read_bytes()).hexdigest()
 cann='/usr/local/Ascend/cann-9.3.0'
 command='set -e\nsource '+shlex.quote(cann+'/set_env.sh')+' >/dev/null 2>&1\n'
 command+='export ASCEND_HOME_PATH='+shlex.quote(cann)+'\nexport DEEPEP_HNS_1825_PI_ON_CHIP=1\nexport CMAKE_BUILD_PARALLEL_LEVEL=4\n'
 command+='cd '+shlex.quote(str(project))+'\npython3 scripts/build_shmem.py --allow-local-changes'
 run('sdk-build',['bash','--noprofile','--norc','-c',command])
 sdk=source/'install/shmem';lib=sdk/'lib/libshmem.so'
 symbols=subprocess.check_output(['nm','-D','--defined-only',str(lib)],text=True,timeout=30)
 assert 'aclshmemx_set_udma_peer_qp_masks' in {s.split()[-1] for s in symbols.splitlines() if s.split()}
 manifest=json.loads((sdk/'deepep-sdk.json').read_text())
 assert manifest['revision']==revision and manifest['build']['source_patches']
 state.update(status='PASS',phase='complete',sdk=str(sdk),sdk_lib_sha256=hashlib.sha256(lib.read_bytes()).hexdigest(),sdk_build=manifest['build'],sparse_api_exported=True)
except Exception as exc:
 state.update(status='FAIL',error_type=type(exc).__name__)
save()
print(json.dumps(state,separators=(',',':')))
sys.exit(0 if state['status']=='PASS' else 1)
