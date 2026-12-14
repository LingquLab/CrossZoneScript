"""Finish the remaining six-size ablation and main anchor without rerunning passed groups."""
import argparse,importlib.util,json
from pathlib import Path

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
 args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
 assert args['run_id']=='small-bs-opt-e5b6781b-20261214-2'
 batch=args['batch'];assert batch in [2,4]
 saved=json.loads((Path.cwd()/'small-bs-opt-run-batch2.json').read_text())
 assert saved['run_id']==args['run_id']
 assert all(n.get('owned_remaining')==0 for group in saved['workers'] for n in group['nodes'])
 if batch==2:
  assert saved['state']=='WORKER_FAILED_OR_CLEANUP_UNCONFIRMED'
  rows=[r for r in saved['results'] if r['label']=='opt_no_inplace_retry1']
  assert sorted(r['bs'] for r in rows)==[32,64,128,256,512,1024]
  assert all(r['correctness'] and r['ranks']==64 and r['samples']==30 for r in rows)
  keep=Path.cwd()/'small-bs-opt-no-inplace-completed.json'
  if not keep.exists():keep.write_text(json.dumps(saved))
 else:
  assert saved['state']=='BATCH_COMPLETE'
  assert all(n.get('rc')==0 for group in saved['workers'] for n in group['nodes'])
  for label in ['opt_no_pre_retry1','main_anchor']:
   rows=[r for r in saved['results'] if r['label']==label]
   assert sorted(r['bs'] for r in rows)==[32,64,128,256,512,1024]
   assert all(r['correctness'] and r['ranks']==64 and r['samples']==30 for r in rows)
 spec=importlib.util.spec_from_file_location('small_bs_opt_six_sizes',Path(__file__).with_name('scan1024.py'))
 scan=importlib.util.module_from_spec(spec);spec.loader.exec_module(scan)
 runner=scan.configure()
 runner.MATRIX[2]=[('opt_no_pre_retry1','candidate',runner.OPT,{'DG_PRE_REDUCE_BEFORE_SHARED':'0'}),('main_anchor','main',runner.MAIN,{})]
 runner.main()

if __name__=='__main__':main()
