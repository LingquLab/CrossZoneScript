"""Build frozen P3 whitelist experiment and compare w32/w16 on host84."""
import ast,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
ns=runpy.run_path(str(HERE/'run_host84_p4b_six_screen.py'),run_name='load_only')
remote=ns['remote'];overlay=json.loads((HERE/'w16-overlay.json').read_text());rev=overlay['revision']
build='/root/deepep-build-validation/ep16-wave-w16-'+rev[:7]+'-host84-build-v1'
remote=remote.replace('measurements-p4b-six-screen-v1','measurements-p3-w16-screen-v1').replace('/root/deepep-build-validation/ep16-wave-p4b-b5d13fa-host84-build-v1',build).replace('b5d13fa12b86434dcd730ee81ccc3cfddd70db79',rev).replace('plan_abi=5','plan_abi=4').replace('EXPECTED_ABI=5','EXPECTED_ABI=4').replace('planned=6','planned=2')
a=remote.index('case_specs=');b=remote.index('\np3build=',a)
remote=remote[:a]+"case_specs=[('4x4-urma-w32-o6','4x4','urma',32,6,256,1),('4x4-urma-w16-o6','4x4','urma',16,6,256,1)]"+remote[b:]
runner=ns['p3'];needle="'--wave-fm-owners-per-peer',str(case['fm_owners_per_peer']),";assert runner.count(needle)==1;runner=runner.replace(needle,'')
code=''
for key,file in [('CHECKER','check_npu_status.py'),('COMPACT','compact_wave_receipt.py'),('OBSERVER','gate0_process_observer.py'),('DIAGNOSTICS','prepare_clockv2_evidence_remote.py')]:code+=key+'='+repr((HERE/file).read_text())+'\n'
code+='P3_RUNNER='+repr(runner)+'\n'+remote
prepare=(HERE/'prepare_gate0_p3_host188_remote.py').read_text()
setup='''import contextlib,io,json
from pathlib import Path
prior=json.loads((Path(BUILD['old'])/'prepare-receipt.json').read_text())
assert prior['revision']==OVERLAY['base_revision'] and prior['plan_abi']==4
captured=io.StringIO();env=dict(BUILD=BUILD,OVERLAY=OVERLAY)
with contextlib.redirect_stdout(captured):
 try:exec(PREPARE,env)
 except SystemExit:pass
prepared=json.loads(captured.getvalue())
if prepared['status']!='PREPARED':
 print(json.dumps({k:prepared.get(k) for k in ('status','phase','error_type','checks')}));raise SystemExit(1)
'''
code='BUILD='+repr(dict(host='90.90.93.84',root=build,old='/root/deepep-build-validation/ep16-p2p3-native-host84-bs256-v1/p3-build-clean-v1'))+'\nOVERLAY='+repr(overlay)+'\nPREPARE='+repr(prepare)+'\n'+setup+code
compile(code,'w16-build-screen','exec');compile(runner,'w16-runner','exec')
if __name__=='__main__':
 ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
 q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=8400)
 Path('w16-screen.stdout.log').write_text(q.stdout);Path('w16-screen.stderr.log').write_text(q.stderr)
 if q.returncode:raise AssertionError('W16 experiment stopped; inspect saved evidence without replay: '+q.stdout[:3000])
 d=json.loads(q.stdout);assert d['status']=='PASS' and d['completed']==2;print(q.stdout.strip())
