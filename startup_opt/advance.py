"""Run deferred CQE and the baseline anchor after validating the completed safe default."""
import argparse,importlib.util,json
from pathlib import Path
def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
 args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
 assert args['run_id']=='startup-opt-e5b6781b-20261214-1' and args['batch']==2
 saved=json.loads((Path.cwd()/'small-bs-opt-run-batch1.json').read_text())
 assert saved['run_id']==args['run_id'] and saved['state']=='BATCH_COMPLETE'
 label=saved['default_completed_label'];assert label.startswith('startup_default_retry')
 assert {r['label'] for r in saved['results']}=={'pull4_baseline',label}
 for name in ['pull4_baseline',label]:
  rows=[r for r in saved['results'] if r['label']==name]
  assert sorted(r['bs'] for r in rows)==[32,64,128,256,512,1024]
  assert all(r['correctness'] and r['bitwise_reference'] and r['ranks']==64 and r['samples']==30 and r['continuous_checks_per_rank']==32 and r['batch_calls']==20 for r in rows)
 assert all(n.get('rc')==0 and n.get('owned_remaining')==0 for w in saved['workers'] for n in w['nodes'])
 assert json.loads((Path.cwd()/'startup-opt-deploy-report.json').read_text())['ready']
 spec=importlib.util.spec_from_file_location('startup_defer_config',Path(__file__).with_name('run.py'))
 module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
 runner=module.configure();runner.main()
if __name__=='__main__':main()
