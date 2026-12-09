"""Two BS correctness/Graph replay checks using prepared token runtime."""
import ast,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
ns=runpy.run_path(str(HERE/'run_host84_p4b_six_screen.py'),run_name='load_only')
runner=ns['p3']
a="'--wave-fm-owners-per-peer',str(case['fm_owners_per_peer']),";assert a in runner;runner=runner.replace(a,'')
a="'--require-clock-alignment','--output'";assert a in runner;runner=runner.replace(a,"'--require-clock-alignment','--check-only','--output'")
a=runner.index("  case_files=list(output.glob(");b=runner.index("  state['correctness'][version]",a)
runner=runner[:a]+'''  correct=list(output.glob('rank-*/bs-*-correctness.json'));assert len(correct)==16
  records=[json.loads(f.read_text()) for f in correct]
  assert all(r['correctness']=='PASS' and r['combine_version']=='token-4x4' and r['bs']==bs and r.get('token_replay_checks')==6 for r in records)
  jetty_files=list(output.glob('rank-*/token-jettys.json'));assert len(jetty_files)==16
  jettys=[json.loads(f.read_text()) for f in jetty_files]
  assert all(j['allocated']<=11 and 0<=j['active']<=6 for j in jettys)
  state['token_evidence']=dict(correctness_ranks=16,signed_replays=6,allocated=sorted({j['allocated'] for j in jettys}),active=sorted({j['active'] for j in jettys}))
'''+runner[b:]
a=runner.index("  state['results'][version]=");b=runner.index('\n  save()',a);runner=runner[:a]+runner[b:]
runner=runner.replace("len(state['results'])==len(CASES)","len(state['correctness'])==len(CASES)")
a="report.update(bs=bs,device_launch=state['device_launch'],revision=prepared['revision'],baseline_reexecuted=False)";assert a in runner;runner=runner.replace(a,a+";report['token_evidence']=state.get('token_evidence')")
code=''
for k,file in [('CHECKER','check_npu_status.py'),('COMPACT','compact_wave_receipt.py'),('OBSERVER','gate0_process_observer.py'),('DIAGNOSTICS','prepare_clockv2_evidence_remote.py')]:code+=k+'='+repr((HERE/file).read_text())+'\n'
code+='RUNNER='+repr(runner)+'\n'
code+=r'''
import contextlib,io,json,shutil
from pathlib import Path
build=Path('/root/deepep-build-validation/ep16-token-b999528-host84-build-v1')
root=Path('/root/deepep-build-validation/ep16-token-b999528-host84-check-v1')
assert not root.exists(),'Preserve saved checks; inspect without replay'
p=json.loads((build/'prepare-receipt.json').read_text());assert p['status']=='PREPARED' and p['revision']=='b999528d4819e70e0c5b3329da2e710f85d50410'
root.mkdir();state=dict(status='PREPARING',completed=0,planned=2,revision=p['revision'],checks=[])
def save():(root/'check-receipt.json').write_text(json.dumps(state,indent=2))
save()
try:
 for bs in (256,512):
  case_root=root/('bs'+str(bs));case_root.mkdir();cfg=json.loads((build/'config.json').read_text());cfg.update(root=str(case_root),bs=bs);(case_root/'config.json').write_text(json.dumps(cfg))
  prepared=dict(p,root=str(case_root),device_launch=False);(case_root/'prepare-receipt.json').write_text(json.dumps(prepared));exec(DIAGNOSTICS,dict(root=case_root,p=prepared))
  fixture=Path(prepared['harness']).parent/'token_combine_fixture.py';text=fixture.read_text()
  needle='    try:\n        rows ='
  inject="    import json\n    destination = args.output / ('rank-'+str(rank))\n    destination.mkdir(parents=True,exist_ok=True)\n    (destination/'token-jettys.json').write_text(json.dumps(dict(allocated=token._prepared.allocated_jettys,active=token._prepared.active_jettys)))\n    try:\n        rows ="
  assert text.count(needle)==1;fixture.write_text(text.replace(needle,inject))
  case=dict(name='token-4x4-bs'+str(bs),mode='token-4x4',fm='mem',wave_tokens=32,clos_owners=6)
  env=dict(ROOT=str(case_root),EXPECTED_REV=p['revision'],EXPECTED_ABI=4,CASES=[case],CHECKER=CHECKER,BENCHMARK_SETTINGS=dict(warmup=5,iters=20,perf_tail=20))
  exec(COMPACT,env);exec(OBSERVER,env);capture=io.StringIO();state['phase']=case['name'];save()
  with contextlib.redirect_stdout(capture):
   try:exec(RUNNER,env)
   except SystemExit:pass
  report=json.loads(capture.getvalue());state['checks'].append(report);save()
  assert report['status']=='PASS','Token check failed'
  observation=report.get('process_observation',{});assert observation.get('samples') and not observation.get('unclassified_devices') and not observation.get('unrecognized_devices'),'ISOLATION_NOT_ESTABLISHED'
  state['completed']+=1;save()
 state['status']='PASS'
except Exception as exc:state.update(status='FAIL',error_type=type(exc).__name__,error=str(exc)[:300])
save();text=json.dumps(state,separators=(',',':'));assert len(text.encode())<=4096;print(text)
raise SystemExit(0 if state['status']=='PASS' else 1)
'''
compile(code,'token-check','exec');compile(runner,'token-runner','exec')
if __name__=='__main__':
 ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
 q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=3000)
 Path('token-check.stdout.log').write_text(q.stdout);Path('token-check.stderr.log').write_text(q.stderr)
 if q.returncode:raise AssertionError('Token device check stopped; preserve evidence: '+q.stdout[:3000])
 d=json.loads(q.stdout);assert d['status']=='PASS' and d['completed']==2;print(q.stdout.strip())
