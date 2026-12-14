"""Advance only pending ablations after validating the completed predecessor."""
import argparse,importlib.util,json
from pathlib import Path

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
 args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
 batch=args['batch'];assert batch in [2,3,4]
 assert args['run_id']=='small-bs-opt-e5b6781b-20261214-2'
 previous=Path.cwd()/('small-bs-opt-run-batch'+str(batch-1)+'.json')
 saved=json.loads(previous.read_text())
 assert saved['run_id']==args['run_id'] and saved['state']=='BATCH_COMPLETE'
 assert all(n.get('rc')==0 and n.get('owned_remaining')==0 for group in saved['workers'] for n in group['nodes'])
 expected={2:{'pull4_retry1','opt_default'},3:{'opt_no_inplace','opt_no_pre'},4:{'main_anchor'}}[batch]
 assert {r['label'] for r in saved['results']}==expected
 for label in expected:
  rows=[r for r in saved['results'] if r['label']==label]
  assert sorted(r['bs'] for r in rows)==[32,64,128,256,512]
  assert all(r['correctness'] and r['ranks']==64 and r['samples']==30 for r in rows)
 baseline=json.loads((Path.cwd()/'small-bs-opt-baseline-completed.json').read_text())
 assert baseline['run_id']==args['run_id'] and len([r for r in baseline['results'] if r['label']=='main'])==5
 spec=importlib.util.spec_from_file_location('pending_small_bs_opt',Path(__file__).with_name('continue.py'))
 resume=importlib.util.module_from_spec(spec);spec.loader.exec_module(resume)
 runner=resume.configured_runner()
 runner.MATRIX[2]=[('opt_no_inplace','candidate',runner.OPT,{'DG_INPLACE_HYBRID_CROSS_MEM_N19':'0'}),('opt_no_pre','candidate',runner.OPT,{'DG_PRE_REDUCE_BEFORE_SHARED':'0'})]
 runner.MATRIX[3]=[('main_anchor','main',runner.MAIN,{})]
 runner.MATRIX[4]=[('opt_pull8','candidate',runner.OPT,{'DG_LL_PULL_STAGES':'8'})]
 runner.main()

if __name__=='__main__':main()
