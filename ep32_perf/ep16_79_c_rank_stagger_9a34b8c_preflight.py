"""Bounded source-fused preflight: occupancy and P04 owned-process absence only."""
import pathlib,json,os,subprocess
PREFLIGHT=pathlib.Path('/root/deepep-build-validation/ep16-C-rank-stagger-9a34b8c-preflight-host79-v1')
assert not PREFLIGHT.exists(),'Existing preflight: inspect before repeating build'
PREFLIGHT.mkdir()
BASE=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-586caf8b9489-host79-v1')
def source_fused_idle(name):
 probe=subprocess.run(['/usr/bin/python3',str(BASE/'check_npu_status.py'),str(BASE/'env_list.json'),'--wait-timeout','0'],capture_output=True,text=True,timeout=45)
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

BROOT=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5e48bc609ff2-host79-v1')
bstate=json.loads((BROOT/'dispatch-state.json').read_text())
assert bstate['status']=='PASSED_32' and len(bstate['runs'])==1 and bstate['runs'][0]['status']=='PASS' and bstate['runs'][0]['post_idle'] is True,'B must finish successfully before C build'
