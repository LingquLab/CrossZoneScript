"""Gate0 on .81 only: plain b9eaad1 then its diagnostic cycle-profile variant."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
REV='b9eaad13e11e2f47f369e5e5ff8e216842ddd126'
BUILD='/root/deepep-build-validation/ep16-wave-p3-clockv2-build-b9eaad1-host81-v1'
BASE='/root/deepep-build-validation/ep16-wave-p3-gate0-b9eaad1-host81-bs256-v1'
PLAIN=BASE+'/plain';PROFILE=BASE+'/profile'
CASES=[dict(name='reduce8-mem-w32-o6',mode='reduce8',fm='mem',wave_tokens=32,clos_owners=6)]
PREPARE=r'''
import json
from pathlib import Path
base=Path(BASE);assert not base.exists(),'Gate0 root exists; inspect saved state without replay'
prior=json.loads((Path(BUILD)/'prepare-receipt.json').read_text());assert prior['status']=='PREPARED' and prior['revision']==REV and prior['plan_abi']==4
# The previous .81 device matrix and A/B are terminal; do not overlap another task.
for name,file in [('ep16-wave-p3-clockv2-first4-b9eaad1-host81-bs256-v1','benchmark-receipt.json'),('ep16-wave-p2p3-clockv2-ab-host81-bs256-v2','ab-receipt.json')]:
 p=json.loads((base.parent/name/file).read_text());assert p['status']=='PASS' and p.get('active') is None
base.mkdir();root=Path(PLAIN);root.mkdir();cfg=json.loads((Path(BUILD)/'config.json').read_text());cfg.update(root=str(root),bs=256)
(root/'config.json').write_text(json.dumps(cfg,indent=2));p=dict(prior,root=str(root),device_launch=False,runtime_reused_from=BUILD)
(root/'prepare-receipt.json').write_text(json.dumps(p,indent=2))
ROOT=PROFILE
exec(compile(PREPARE_PROFILE,'p3-profile-prepare','exec'))
'''
TAIL=r'''
import contextlib,io,json
from pathlib import Path
for kind,path in [('plain',PLAIN),('profile',PROFILE)]:
 env=dict(ROOT=path,EXPECTED_REV=REV,EXPECTED_ABI=4,CASES=CASES,CHECKER=CHECKER,__name__='p3_gate0_case');exec(COMPACT,env)
 captured=io.StringIO()
 with contextlib.redirect_stdout(captured):
  try:exec(compile(RUNNER,'p3_gate0_runner','exec'),env)
  except SystemExit as exc:exitcode=exc.code
 text=captured.getvalue();(Path(BASE)/(kind+'-summary.json')).write_text(text)
 if exitcode:
  print(text.strip());raise SystemExit(exitcode)
exec(compile(COLLECT,'p3_gate0_collect','exec'))
'''
runner=(HERE/'remote_run_wave_p2p3_clockv2_ab_case.py').read_text()
old="state['historical_baseline']=dict(host='90.90.93.79',bs=256,revision='a58af67c438e689ee9de3e3348a3c2e519513834',slow_mean_us=116.87662,slow_p99_us=120.206,reexecuted=False)"
new="state['historical_baseline']=dict(host='90.90.93.81',bs=256,revision='048f743ef4330c1cce2d556aa4229b9a470a57a2',slow_mean_us=216.80554,slow_p99_us=235.053,reexecuted=False)"
assert runner.count(old)==1;runner=runner.replace(old,new)
code='REV='+repr(REV)+'\nBUILD='+repr(BUILD)+'\nBASE='+repr(BASE)+'\nPLAIN='+repr(PLAIN)+'\nPROFILE='+repr(PROFILE)+'\nCASES='+repr(CASES)+'\nMANIFEST='+repr(json.loads((HERE/'p3-gate0-profile-manifest.json').read_text()))+'\n'
for key,file in [('CHECKER','check_npu_status.py'),('INSTRUMENT','instrument_wave_p3_gate0.py'),('READER','wave_p3_gate0_reader.py'),('PREPARE_PROFILE','prepare_p3_gate0_profile_remote.py'),('COMPACT','compact_wave_receipt.py'),('ANALYZER','summarize_wave_p3_gate0.py'),('COLLECT','collect_p3_gate0_profile_remote.py')]:code+=key+'='+repr((HERE/file).read_text())+'\n'
code+='RUNNER='+repr(runner)+'\n'+PREPARE+'\n'+TAIL
q=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=code,capture_output=True,text=True,timeout=3000)
Path('gate0-stage-profile.stdout.log').write_text(q.stdout);Path('gate0-stage-profile.stderr.log').write_text(q.stderr)
assert len(q.stdout.encode())<=4096
if q.returncode:
 try:d=json.loads(q.stdout);detail={k:d.get(k) for k in ['status','phase','active','failures']}
 except (ValueError,TypeError):detail=dict(status='READ_SAVED_GATE0_PREPARE_OR_TEST_RECEIPT')
 raise AssertionError('Gate0 stopped; preserve saved state without replay: '+json.dumps(detail,separators=(',',':'))[:1400])
d=json.loads(q.stdout);assert d['status']=='PASS' and d['ranks']==16 and d['bs']==256
print(q.stdout.strip())
