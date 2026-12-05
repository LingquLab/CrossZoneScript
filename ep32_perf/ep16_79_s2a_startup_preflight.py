"""Bounded source-fused preflight: occupancy and P04 owned-process absence only."""
import pathlib,json,os,subprocess
PREFLIGHT=pathlib.Path('/root/deepep-build-validation/ep16-s2a-startup-planning-4ff6aa1-preflight-host79-v3')
assert not PREFLIGHT.exists(),'Existing preflight: inspect before repeating build'
assert not pathlib.Path('/root/deepep-build-validation/ep16-2x8p-4ff6aa1eb3d3-host79-v1').exists(),'Candidate effects appeared after recovery; inspect before build'
PREFLIGHT.mkdir()
BASE=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-586caf8b9489-host79-v1')
def source_fused_idle(name):
 probe=subprocess.run(['/usr/bin/python3',str(BASE/'check_npu_status.py'),str(BASE/'env_list.json'),'--wait-timeout','120','--interval','5'],capture_output=True,text=True,timeout=135)
 (PREFLIGHT/(name+'.json')).write_text(probe.stdout)
 assert probe.returncode==0 and json.loads(probe.stdout)['safe_to_use'],'Occupancy busy or unknown at '+name
conflicts=[]
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdigit() or int(proc.name)==os.getpid():continue
 try:
  argv=(proc/'cmdline').read_bytes().split(b'\0');cmd=b' '.join(argv).decode(errors='replace');exe=pathlib.Path(argv[0].decode(errors='replace')).name if argv else ''
  p04=('/P04-' in cmd and 'deepep-build-validation' in cmd) or ('test_ep16_preready_diagnostic.py' in cmd) or ('ep16-deepep-input-08449b908978-host79-v1' in cmd)
  build=exe in ['bisheng','ccec','ninja','cmake','make'] or ('setup.py' in cmd and any(x in cmd for x in ['build','bdist_wheel']))
  tilexr_active='ep16-direct-first-deepep-input-76f1b450b7c7' in cmd
  if p04 or build or tilexr_active:conflicts.append(int(proc.name))
 except OSError:pass
assert not conflicts,'Existing owned experiment or concurrent build present; leave it untouched: '+str(conflicts)
source_fused_idle('pre-build-idle')
os.environ['DEEPEP_EP16_PREREADY_DIAGNOSTIC']='OFF'
os.environ['DEEPEP_EP16_RECEIVER_DIAGNOSTIC']='OFF'

import hashlib
FROZEN_A=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-b1d6ceb198de-host79-v1');frozen_a_build=json.loads((FROZEN_A/'build-result.json').read_text())
FROZEN_SDK=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5abd8cb157e1-host79-v1/source/third-party/shmem/install/shmem')
assert pathlib.Path(frozen_a_build['SHMEM_ROOT'])==FROZEN_SDK
FROZEN_MANIFEST='5cd9d5fd6b8345d4464a2590c3ea829840d7f7ec28b633a52365d12978d5bcfb'
FROZEN_LIBS={'libshmem_utils.so':'248153a6e17274986775f4712325b6770b82be8323a23122c1ee318d06d13c97','aclshmem_bootstrap_config_store.so':'f70c93ae8abefe3b82435f6a9bd2b7c32423f5fb582c5d3cec9957ab9412f96e','aclshmem_bootstrap_uid.so':'3876c294f237fd15cbe82424008682c47209331191603aa3f2b6c884f1e79c74','libshmem.so':'2d72cabfe7b7ca37304ccaeee8fafa6f58a08d613c60583d94040610b68d83bb'}
assert hashlib.sha256((FROZEN_SDK/'deepep-sdk.json').read_bytes()).hexdigest()==FROZEN_MANIFEST
assert all(hashlib.sha256((FROZEN_SDK/'lib'/k).read_bytes()).hexdigest()==v for k,v in FROZEN_LIBS.items())
