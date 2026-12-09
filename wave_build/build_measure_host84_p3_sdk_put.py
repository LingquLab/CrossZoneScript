"""P3 transport-only SDK switch: compile, exact checks and four strict-clock screens."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
ns=runpy.run_path(str(HERE/'run_host84_p4b_six_screen.py'),run_name='load_only')
overlay=json.loads((HERE/'wave-sdk-put-overlay.json').read_text());rev=overlay['revision'];assert rev=='48f0d6565f95a3a0d2a2085fc249245304df10ca'
build='/root/deepep-build-validation/ep16-wave-sdk-put-48f0d65-host84-build-v1'
remote=ns['remote'].replace('measurements-p4b-six-screen-v1','measurements-p3-sdk-put-48f0d65-v1').replace('/root/deepep-build-validation/ep16-wave-p4b-b5d13fa-host84-build-v1',build).replace('b5d13fa12b86434dcd730ee81ccc3cfddd70db79',rev).replace('plan_abi=5','plan_abi=4').replace('EXPECTED_ABI=5','EXPECTED_ABI=4').replace('planned=6','planned=4')
a=remote.index('case_specs=');b=remote.index('\np3build=',a)
specs=[(f'bs{bs}-{mode}-{fm}-w32-o6',mode,fm,32,6,bs,1) for bs in (256,512) for mode,fm in [('reduce8','mem'),('4x4','urma')]]
remote=remote[:a]+'case_specs='+repr(specs)+remote[b:]
runner=ns['p3'];arg="'--wave-fm-owners-per-peer',str(case['fm_owners_per_peer']),";assert runner.count(arg)==1;runner=runner.replace(arg,'')
code=''
for k,file in [('CHECKER','check_npu_status.py'),('COMPACT','compact_wave_receipt.py'),('OBSERVER','gate0_process_observer.py'),('DIAGNOSTICS','prepare_clockv2_evidence_remote.py')]:code+=k+'='+repr((HERE/file).read_text())+'\n'
code+='P3_RUNNER='+repr(runner)+'\n'+remote
prepare='BUILD='+repr(dict(host='90.90.93.84',root=build,old='/root/deepep-build-validation/ep16-p2p3-native-host84-bs256-v1/p3-build-clean-v1'))+'\nOVERLAY='+repr(overlay)+'\n'+(HERE/'prepare_gate0_p3_host188_remote.py').read_text()
code='PREPARE_CODE='+repr(prepare)+'\nMEASURE_CODE='+repr(code)+r'''
import contextlib,io,json
for label,source in [('build',PREPARE_CODE),('exact-and-kernel-screen',MEASURE_CODE)]:
 captured=io.StringIO();exit_code=0
 with contextlib.redirect_stdout(captured):
  try:exec(compile(source,label,'exec'),{})
  except SystemExit as exc:exit_code=exc.code
 result=json.loads(captured.getvalue())
 if exit_code or result.get('status') not in ('PREPARED','PASS'):
  result['pipeline_stage']=label
  text=json.dumps(result,separators=(',',':'));assert len(text.encode())<=4096;print(text);raise SystemExit(1)
 if label=='exact-and-kernel-screen':
  result['transport']='P3 Wave: SDK explicit-QP put actions, no manual WQE/SQ/doorbell'
  text=json.dumps(result,separators=(',',':'));assert len(text.encode())<=4096;print(text)
'''
compile(code,'p3-sdk-pipeline','exec')
if __name__=='__main__':
 ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
 q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=8400)
 Path('p3-sdk.stdout.log').write_text(q.stdout);Path('p3-sdk.stderr.log').write_text(q.stderr)
 if q.returncode:raise AssertionError('P3 SDK-put pipeline stopped; preserve evidence: '+q.stdout[:3500])
 result=json.loads(q.stdout);assert result['status']=='PASS' and result['completed']==4;print(q.stdout.strip())
