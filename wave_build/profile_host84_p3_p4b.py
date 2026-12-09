"""Adjacent plain/instrumented BS256 comparisons, three cases, no protocol edits."""
import ast,hashlib,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
base=ast.parse((HERE/'run_step1_four_bs256_host84.py').read_text());ns={'HERE':HERE}
exec(compile(ast.Module(body=[n for n in base.body if isinstance(n,ast.FunctionDef) and n.name=='runner'],type_ignores=[]),'runner','exec'),ns)
runner=ns['runner']('remote_run_wave_p2p3_clockv2_ab_case.py')
needle="'--wave-clos-owners',str(case['clos_owners']),"
runner=runner.replace(needle,needle+"*(['--wave-fm-owners-per-peer',str(case['fm_owners_per_peer'])] if EXPECTED_ABI==5 else []),")
prepare=(HERE/'prepare_p3_gate0_profile_remote.py').read_text().replace("prior['plan_abi']==4","prior['plan_abi']==ABI")
reader=(HERE/'wave_p3_gate0_reader.py').read_text().replace('config[0]==4','config[0] in (4,5)')
manifest=json.loads((HERE/'p3-gate0-profile-manifest.json').read_text())
# Manifest stored separately so the green entry never depends on blue paths.
p4manifest=json.loads((HERE/'p4b-profile-manifest.json').read_text())
code=''
for key,file in [('CHECKER','check_npu_status.py'),('COMPACT','compact_wave_receipt.py'),('OBSERVER','gate0_process_observer.py'),('INSTRUMENT','instrument_wave_p3_gate0.py'),('ANALYZER','summarize_wave_p3_gate0.py'),('DIAGNOSTICS','prepare_clockv2_evidence_remote.py')]:code+=key+'='+repr((HERE/file).read_text())+'\n'
code+='RUNNER='+repr(runner)+'\nPREPARE_PROFILE='+repr(prepare)+'\nREADER='+repr(reader)+'\nMANIFESTS='+repr({4:manifest,5:p4manifest})+'\n'
code+=r'''
import contextlib,io,json,sys,types
from pathlib import Path
base=Path('/root/deepep-build-validation/ep16-host84-p3-p4b-stage-profile-v1')
assert not base.exists(),'Preserve evidence; inspect before replay'
base.mkdir();state=dict(status='PREPARING',host='90.90.93.84',bs=256,completed=0,planned=3,cases=[])
def save(): (base/'receipt.json').write_text(json.dumps(state,indent=2))
save()
specs=[('p3-4x4-urma','b9eaad13e11e2f47f369e5e5ff8e216842ddd126',4,'/root/deepep-build-validation/ep16-p2p3-native-host84-bs256-v1/p3-build-clean-v1','4x4','urma',1),('p3-reduce8-mem','b9eaad13e11e2f47f369e5e5ff8e216842ddd126',4,'/root/deepep-build-validation/ep16-p2p3-native-host84-bs256-v1/p3-build-clean-v1','reduce8','mem',1),('p4b-4x4-mem-f3','b5d13fa12b86434dcd730ee81ccc3cfddd70db79',5,'/root/deepep-build-validation/ep16-wave-p4b-b5d13fa-host84-build-v1','4x4','mem',3)]
try:
 # Finish all compiler work before measuring.
 for label,REV,ABI,BUILD,mode,fm,fowners in specs:
  state['phase']='prepare-'+label;save();parent=base/label;parent.mkdir();plain=parent/'plain';plain.mkdir()
  prior=json.loads((Path(BUILD)/'prepare-receipt.json').read_text());assert prior['status']=='PREPARED' and prior['revision']==REV and prior['plan_abi']==ABI
  cfg=json.loads((Path(BUILD)/'config.json').read_text());cfg.update(root=str(plain),bs=256);(plain/'config.json').write_text(json.dumps(cfg))
  p=dict(prior,root=str(plain),device_launch=False);(plain/'prepare-receipt.json').write_text(json.dumps(p))
  exec(DIAGNOSTICS,dict(root=plain,p=p))
  env=dict(BUILD=BUILD,ROOT=str(parent/'profile'),REV=REV,ABI=ABI,MANIFEST=MANIFESTS[ABI],INSTRUMENT=INSTRUMENT,READER=READER)
  exec(PREPARE_PROFILE,env)
 for label,REV,ABI,BUILD,mode,fm,fowners in specs:
  parent=base/label;case=dict(name=label,mode=mode,fm=fm,wave_tokens=32,clos_owners=6,fm_owners_per_peer=fowners)
  timings={}
  for kind in ('plain','profile'):
   state['phase']=label+'-'+kind;save();root=parent/kind
   env=dict(ROOT=str(root),EXPECTED_REV=REV,EXPECTED_ABI=ABI,CASES=[case],CHECKER=CHECKER,BENCHMARK_SETTINGS=dict(warmup=5,iters=20,perf_tail=20))
   exec(COMPACT,env);exec(OBSERVER,env);capture=io.StringIO()
   with contextlib.redirect_stdout(capture):
    try:exec(RUNNER,env)
    except SystemExit:pass
   report=json.loads(capture.getvalue());(parent/(kind+'-summary.json')).write_text(json.dumps(report,indent=2))
   assert report['status']=='PASS',json.dumps(dict(status=report['status'],failures=report.get('failures')))
   obs=report.get('process_observation',{});assert obs.get('samples') and not obs.get('unclassified_devices') and not obs.get('unrecognized_devices'),'ISOLATION_NOT_ESTABLISHED'
   timings[kind]=json.loads((root/'benchmark-receipt.json').read_text())['results'][label]['slow_mean_us']
  mod=types.ModuleType('instrument_wave_p3_gate0');exec(INSTRUMENT,mod.__dict__);sys.modules[mod.__name__]=mod
  ns={};exec(ANALYZER,ns)
  files=sorted((parent/'profile/results'/label).glob('rank-*/bs-256-wave-p3-gate0-profile.json'));assert len(files)==16
  raw=[json.loads(f.read_text()) for f in files];result=ns['summarize_profiles'](raw)
  result.update(case=label,revision=REV,bs=256,plain_us=timings['plain'],instrumented_us=timings['profile'],ratio=timings['profile']/timings['plain'])
  result['jettys']={k:sorted({r[k] for r in raw}) for k in ('allocated_jettys','active_jettys')}
  (parent/'stage-summary.json').write_text(json.dumps(result,indent=2))
  columns=['duration','setup','cache_read','send0','send1','quiet','scan_s0','scan_s1','partial_join','summary_publish','incoming_poll','partial_poll','partial_compute_issue','final_compute_issue','send_enqueue','send_publish','credit_join','coordinator_loop']
  indices=[result['columns'].index(k) for k in columns]
  compact={k:result[k] for k in ('case','revision','plain_us','instrumented_us','ratio','jettys')}
  compact['roles']={role:[round(values[i],2) for i in indices] for role,values in result['roles'].items()}
  state['columns']=columns;state['cases'].append(compact);state['completed']+=1;save()
 state['status']='PASS'
except Exception as exc:state.update(status='FAIL',error_type=type(exc).__name__,error=str(exc)[:500])
state['accounting']='Inclusive per-core medians; overlapping fields/cores cannot be summed. Issue times are not DMA execution. Plain/profile are separate runs; 20 samples are screening only.'
save();text=json.dumps(state,separators=(',',':'));assert len(text.encode())<=4096;print(text)
raise SystemExit(0 if state['status']=='PASS' else 1)
'''
compile(code,'host84-profile','exec');compile(runner,'runner','exec')
if __name__=='__main__':
 ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
 q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=7200)
 Path('host84-profile.stdout.log').write_text(q.stdout);Path('host84-profile.stderr.log').write_text(q.stderr)
 if q.returncode:raise AssertionError('Profiling stopped; inspect saved evidence without replay: '+q.stdout[:3000])
 result=json.loads(q.stdout);assert result['status']=='PASS' and result['completed']==3;print(q.stdout.strip())
