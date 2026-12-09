"""Strict-clock BS256/512 token kernel screening after exact replay acceptance."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
ns=runpy.run_path(str(HERE/'run_host84_p4b_six_screen.py'),run_name='load_only')
remote=ns['remote'];rev='b999528d4819e70e0c5b3329da2e710f85d50410'
remote=remote.replace('measurements-p4b-six-screen-v1','measurements-token-b999528-screen-v1').replace('/root/deepep-build-validation/ep16-wave-p4b-b5d13fa-host84-build-v1','/root/deepep-build-validation/ep16-token-b999528-host84-build-v1').replace('b5d13fa12b86434dcd730ee81ccc3cfddd70db79',rev).replace('plan_abi=5','plan_abi=4').replace('EXPECTED_ABI=5','EXPECTED_ABI=4').replace('planned=6','planned=2')
a=remote.index('case_specs=');b=remote.index('\np3build=',a)
remote=remote[:a]+"case_specs=[('token-4x4-bs256','token-4x4','mem',32,6,256,1),('token-4x4-bs512','token-4x4','mem',32,6,512,1)]"+remote[b:]
# Admission requires saved full device acceptance, not only compilation.
anchor='save()\ncase_specs='
guard="""save()
acceptance=json.loads(Path('/root/deepep-build-validation/ep16-token-b999528-host84-check-v1/check-receipt.json').read_text())
assert acceptance['status']=='PASS' and acceptance['completed']==2 and acceptance['revision']=='b999528d4819e70e0c5b3329da2e710f85d50410'
case_specs="""
assert remote.count(anchor)==1;remote=remote.replace(anchor,guard)
runner=ns['p3'];needle="'--wave-fm-owners-per-peer',str(case['fm_owners_per_peer']),";assert runner.count(needle)==1;runner=runner.replace(needle,'')
assert "d['wave_tokens']==case['wave_tokens']" in runner
runner=runner.replace("d['wave_tokens']==case['wave_tokens']","d['wave_tokens'] is None").replace("r['wave_tokens']==case['wave_tokens']","r['wave_tokens'] is None")
needle="  state['correctness'][version]=";assert runner.count(needle)==1
runner=runner.replace(needle,"  assert all(r.get('token_replay_checks')==6 for r in records)\n"+needle)
code=''
for key,file in [('CHECKER','check_npu_status.py'),('COMPACT','compact_wave_receipt.py'),('OBSERVER','gate0_process_observer.py'),('DIAGNOSTICS','prepare_clockv2_evidence_remote.py')]:code+=key+'='+repr((HERE/file).read_text())+'\n'
code+='P3_RUNNER='+repr(runner)+'\n'+remote
compile(code,'token-screen','exec');compile(runner,'token-performance-runner','exec')
if __name__=='__main__':
 ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
 q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=7200)
 Path('token-screen.stdout.log').write_text(q.stdout);Path('token-screen.stderr.log').write_text(q.stderr)
 if q.returncode:raise AssertionError('Token performance screening stopped; preserve evidence: '+q.stdout[:3000])
 result=json.loads(q.stdout);assert result['status']=='PASS' and result['completed']==2;print(q.stdout.strip())
