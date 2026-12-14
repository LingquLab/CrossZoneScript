"""Retry only the interrupted default group; preserve baseline and advance to defer/anchor."""
import argparse,contextlib,importlib.util,io,json
from pathlib import Path
RUN='startup-opt-e5b6781b-20261214-1'
SIZES=[32,64,128,256,512,1024]
def validate(rows,label):
 rows=[r for r in rows if r['label']==label]
 assert sorted(r['bs'] for r in rows)==SIZES,'INCOMPLETE_'+label
 assert all(r['correctness'] and r['bitwise_reference'] and r['ranks']==64 and r['samples']==30 and r['continuous_checks_per_rank']==32 and r['batch_calls']==20 for r in rows)
 return rows
def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
 args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
 assert args['run_id']==RUN and args['batch'] in [1,2]
 root=Path.cwd();path=root/'small-bs-opt-run-batch1.json';saved=json.loads(path.read_text())
 assert saved['run_id']==RUN
 assert all(n.get('owned_remaining')==0 for w in saved['workers'] for n in w['nodes']),'CLEANUP_NOT_CONFIRMED'
 baseline=validate(saved['results'],'pull4_baseline')
 deployment=json.loads((root/'startup-opt-deploy-report.json').read_text());assert deployment['ready']
 spec=importlib.util.spec_from_file_location('startup_config',Path(__file__).with_name('run.py'))
 module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);runner=module.configure()
 if args['batch']==2:
  assert saved['state']=='BATCH_COMPLETE'
  validate(saved['results'],'startup_default_retry1')
  assert all(n.get('rc')==0 for w in saved['workers'] for n in w['nodes'])
  runner.main();return
 assert saved['state']=='WORKER_FAILED_OR_CLEANUP_UNCONFIRMED'
 assert {r['label'] for r in saved['results']}=={'pull4_baseline'}
 prior=root/'startup-opt-batch1-before-default-retry1.json'
 assert not prior.exists(),'RETRY_ALREADY_ATTEMPTED_INSPECT_STATE'
 prior.write_text(json.dumps(saved))
 baseline_workers=[w for w in saved['workers'] if w['label']=='pull4_baseline']
 assert len(baseline_workers)==1 and all(n.get('rc')==0 for n in baseline_workers[0]['nodes'])
 runner.MATRIX[1]=[('startup_default_retry1','startup',module.CAND,{})]
 status=0
 with contextlib.redirect_stdout(io.StringIO()):
  try:runner.main()
  except SystemExit as e:status=e.code if isinstance(e.code,int) else 1
 current=json.loads(path.read_text());assert current['run_id']==RUN
 assert all(r['label']=='startup_default_retry1' for r in current['results'])
 current['results']=baseline+current['results'];current['workers']=baseline_workers+current.get('workers',[])
 current['baseline_preserved_from']='startup-opt-batch1-before-default-retry1.json'
 path.write_text(json.dumps(current))
 print(json.dumps(current,separators=(',',':')))
 if status:raise SystemExit(status)
if __name__=='__main__':main()
