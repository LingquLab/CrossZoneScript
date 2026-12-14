"""Resume pending groups only, retaining this run's completed main reference."""
import argparse,importlib.util,json,sys
from pathlib import Path

def load(name,path):
 spec=importlib.util.spec_from_file_location(name,path)
 module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
 return module

def configured_runner():
 relocated=load('small_bs_opt_relocated',Path(__file__).with_name('relocate_run.py'))
 runner=relocated.configured_runner()
 old="SUPERVISOR.split('env=dict(os.environ)')[0]"
 assert runner.engine.HOST.count(old)==1
 runner.engine.HOST=runner.engine.HOST.replace(old,"SUPERVISOR.split('env=dict(os.environ')[0]")
 host=runner.engine.HOST
 assert host.count('def external():')==1
 host=host.replace('def external():','last_probe=[]\ndef external():\n last_probe.clear()')
 needle="ids=re.findall(r'(?im)Process id\\s*:\\s*(\\d+)',p.stdout)"
 assert host.count(needle)==1,'NPU_PID_CAPTURE_ANCHOR_CHANGED'
 host=host.replace(needle,needle+"\n   last_probe.append({'device':i,'reported_pids':[int(pid) for pid in ids]})")
 needle="r['interference']=observed"
 assert host.count(needle)==1
 host=host.replace(needle,needle+";r['interference_evidence']=sorted(last_probe,key=lambda row:row['device'])")
 compile(host,'pending-groups-host','exec');runner.engine.HOST=host
 return runner

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
 args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
 assert args['run_id']=='small-bs-opt-e5b6781b-20261214-2'
 saved=json.loads((Path.cwd()/'small-bs-opt-run-batch1.json').read_text())
 assert saved['run_id']==args['run_id']
 main_rows=[r for r in saved['results'] if r['label']=='main']
 assert sorted(r['bs'] for r in main_rows)==[32,64,128,256,512]
 assert all(r['correctness'] and r['ranks']==64 and r['samples']==30 for r in main_rows)
 assert all(n.get('owned_remaining')==0 for group in saved['workers'] for n in group['nodes'])
 # Keep the saved baseline intact before the runner writes its next report.
 report=Path.cwd()/'small-bs-opt-baseline-completed.json'
 if not report.exists():report.write_text(json.dumps(saved))
 runner=configured_runner()
 runner.MATRIX[1]=[('pull4_retry1','pull4',runner.PULL4,{}),('opt_default','candidate',runner.OPT,{})]
 runner.MATRIX[2]=[('opt_no_inplace','candidate',runner.OPT,{'DG_INPLACE_HYBRID_CROSS_MEM_N19':'0'}),('opt_no_pre','candidate',runner.OPT,{'DG_PRE_REDUCE_BEFORE_SHARED':'0'})]
 runner.MATRIX[3]=[('main_anchor','main',runner.MAIN,{})]
 runner.main()

if __name__=='__main__':main()
