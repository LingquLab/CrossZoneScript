"""Six bounded ABI5 screens, reusing prepared runtime; stop on any failed gate."""
import ast,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
base=(HERE/'run_step1_four_bs256_host84.py').read_text()
tree=ast.parse(base)
remote=next(ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='CODE' for t in n.targets))
ns={'HERE':HERE};exec(compile(ast.Module(body=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='runner'],type_ignores=[]),'runner','exec'),ns)
def replace(old,new):
 global remote
 assert old in remote,old
 remote=remote.replace(old,new)
replace('ep16-gate0-step1-host84-bs256-v1','ep16-gate0-step1-host84-bs256-v2')
replace("root=parent/'measurements'","root=parent/'measurements-p4b-six-screen-v1'")
a=remote.index('case_specs=');b=remote.index('\np3build=',a)
specs=[(f'bs{bs}-4x4-mem-w32-o6-f{fmowners}','4x4','mem',32,6,bs,fmowners) for bs in (256,512) for fmowners in (1,3,4)]
remote=remote[:a]+'case_specs='+repr(specs)+remote[b:]
replace('/root/deepep-build-validation/ep16-p2p3-native-host84-bs256-v1/p3-build-clean-v1','/root/deepep-build-validation/ep16-wave-p4b-b5d13fa-host84-build-v1')
replace('b9eaad13e11e2f47f369e5e5ff8e216842ddd126','b5d13fa12b86434dcd730ee81ccc3cfddd70db79')
replace('for name,mode,fm,wave,owners in case_specs:','for name,mode,fm,wave,owners,case_bs,fm_owners in case_specs:')
replace('cfg.update(root=str(case_root),bs=256)','cfg.update(root=str(case_root),bs=case_bs)')
replace('clos_owners=owners)','clos_owners=owners,fm_owners_per_peer=fm_owners)')
replace('EXPECTED_ABI=4,CASES=[case]','EXPECTED_ABI=5,BENCHMARK_SETTINGS=dict(warmup=5,iters=20,perf_tail=20),CASES=[case]')
# Save full private state, export only bounded case results and gate outcomes.
summary='''
def export():
 result=dict(status=state['status'],host=state['host'],revision='b5d13fa12b86434dcd730ee81ccc3cfddd70db79',plan_abi=5,phase=state.get('phase'),planned=6,sampled_isolation_pass=state.get('sampled_isolation_pass',False),settings=dict(warmup=5,iters=20,clock_protocol=2),cases=[])
 for name,r in state['cases'].items():
  item=dict(case=name,bs=r.get('bs'),status=r['status'],results=r.get('results',[]),failures=r.get('failures',[]),process_observation=r.get('process_observation',{}))
  result['cases'].append(item)
 result['completed']=sum(x['status']=='PASS' for x in result['cases'])
 result['error_type']=state.get('error_type')
 text=json.dumps(result,separators=(',',':'));assert len(text.encode())<=4096
 return text
'''
replace('save()\ncase_specs=',summary+'\nsave()\ncase_specs=')
replace("print(json.dumps(state,separators=(',',':')))", 'print(export())')
replace("text=json.dumps(state,separators=(',',':'));assert len(text.encode())<=4096",'text=export()')
p3=ns['runner']('remote_run_wave_p2p3_clockv2_ab_case.py')
assert 'assert bs==256' in p3;p3=p3.replace('assert bs==256','assert bs in (256,512)')
needle="'--wave-clos-owners',str(case['clos_owners']),"
assert p3.count(needle)==1;p3=p3.replace(needle,needle+"'--wave-fm-owners-per-peer',str(case['fm_owners_per_peer']),")
code=''
for key,file in [('CHECKER','check_npu_status.py'),('COMPACT','compact_wave_receipt.py'),('OBSERVER','gate0_process_observer.py'),('DIAGNOSTICS','prepare_clockv2_evidence_remote.py')]:code+=key+'='+repr((HERE/file).read_text())+'\n'
code+='P3_RUNNER='+repr(p3)+'\n'+remote
compile(code,'p4b-six-remote','exec');compile(p3,'p4b-runner','exec')
if __name__=='__main__':
 ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
 q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=8400)
 Path('p4b-six.stdout.log').write_text(q.stdout);Path('p4b-six.stderr.log').write_text(q.stderr)
 if q.returncode:
  try:detail=json.loads(q.stdout)
  except ValueError:detail=dict(status='READ_SAVED_LOGS')
  raise AssertionError('P4B screening stopped; preserve evidence without replay: '+json.dumps(detail,separators=(',',':'))[:3000])
 result=json.loads(q.stdout);assert result['status']=='PASS' and result['completed']==6
 assert len(q.stdout.encode())<=4096;print(q.stdout.strip())
