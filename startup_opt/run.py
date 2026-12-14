"""Compare fixed baseline, safe default and deferred-CQE with six-size continuous checks."""
import argparse,importlib.util,json
from pathlib import Path

BASE='cb8f76b5e5bcb9dd8de8a424822c9acbc7a3a2a6'
CAND='0fd0efd747076001daa28d2f18e06c4a1af2224c'

def configure():
 path=Path(__file__).resolve().parents[1]/'small_bs_opt/scan1024.py'
 spec=importlib.util.spec_from_file_location('startup_six_size',path)
 scan=importlib.util.module_from_spec(spec);spec.loader.exec_module(scan)
 runner=scan.configure()
 runner.MATRIX[1]=[('pull4_baseline','pull4',BASE,{}),('startup_default','startup',CAND,{})]
 runner.MATRIX[2]=[('startup_defer64','startup',CAND,{'DG_DEFER_FINAL_CQE':'64'}),('pull4_anchor','pull4',BASE,{})]
 sup=runner.engine.SUPERVISOR
 assert sup.count("str(root/'worker1024.py')")==1
 runner.engine.SUPERVISOR=sup.replace("str(root/'worker1024.py')","str(root/'worker_startup.py')")
 original=runner.jump_source
 def jump():
  s=original()
  needle="'create_reference':label in ('main','main_1024')"
  assert s.count(needle)==1
  s=s.replace(needle,"'create_reference':label=='pull4_baseline'")
  s=s.replace('47100+BATCH*10+number','49300+BATCH*10+number')
  needle="assert all(c['bs']==bs and c['correctness'] and len(c['samples_us'])==30 and c['references']==cases[0]['references'] for c in cases)"
  assert s.count(needle)==1
  s=s.replace(needle,needle+"\n    assert all(c['bitwise_reference'] and c['continuous_checks']==32 and c['batch_calls']==20 for c in cases)")
  needle="'max_diff':max(c['max_diff'] for c in cases)"
  assert s.count(needle)==1
  s=s.replace(needle,needle+",'bitwise_reference':True,'continuous_checks_per_rank':32,'batch_calls':20,'batch_mean_max_rank_us':max(c['batch_mean_us'] for c in cases),'final_drain128_call_max_us':max((c['final_drain_call_us'] for c in cases if c['final_drain_call_us'] is not None),default=None)")
  compile(s,'startup-jump','exec')
  return s
 runner.jump_source=jump
 return runner

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
 args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
 batch=args['batch'];assert batch in [1,2]
 assert args['run_id']=='startup-opt-e5b6781b-20261214-1'
 deployed=json.loads((Path.cwd()/'startup-opt-deploy-report.json').read_text())
 assert deployed['ready'] and len(deployed['nodes'])==8
 if batch==2:
  saved=json.loads((Path.cwd()/'small-bs-opt-run-batch1.json').read_text())
  assert saved['run_id']==args['run_id'] and saved['state']=='BATCH_COMPLETE'
  assert all(n.get('rc')==0 and n.get('owned_remaining')==0 for w in saved['workers'] for n in w['nodes'])
  assert {r['label'] for r in saved['results']}=={'pull4_baseline','startup_default'}
  for label in ['pull4_baseline','startup_default']:
   rows=[r for r in saved['results'] if r['label']==label]
   assert sorted(r['bs'] for r in rows)==[32,64,128,256,512,1024]
   assert all(r['correctness'] and r['bitwise_reference'] and r['continuous_checks_per_rank']==32 for r in rows)
 runner=configure();runner.main()

if __name__=='__main__':main()
