"""Clean the interrupted run with strict identity checks, repair stop handling, then resume."""
import argparse,importlib.util,json,sys,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'mega_env'))
from pod_probe import run_jump

def load(name,path):
 spec=importlib.util.spec_from_file_location(name,path)
 module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
 return module

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
 args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
 interrupted=args['interrupted_run_id']
 assert interrupted=='small-bs-opt-e5b6781b-20261214-1'
 assert args['run_id']!=interrupted
 root=Path(__file__).resolve().parents[1]
 recovery=load('strict_process_recovery',root/'hybrid_bench/recover_processes.py')
 old="root='/workspace/hybrid-e5b6781b-node'+str(INDEX)"
 assert recovery.HOST.count(old)==1
 host=recovery.HOST.replace(old,"root=('/dev/shm/' if INDEX==1 else '/workspace/')+'small-bs-opt-e5b6781b-node'+str(INDEX)")
 code='RUN='+repr(interrupted)+'\nCONTAINER='+repr(recovery.CONTAINER)+'\nHOST='+repr(host)+'\n'+recovery.JUMP
 with tempfile.TemporaryFile() as stream:
  stream.write(code.encode());stream.seek(0)
  result=json.loads(run_jump(args,'python3 -',input_file=stream,timeout=70))
 (Path.cwd()/'small-bs-opt-process-recovery.json').write_text(json.dumps(result))
 assert len(result['nodes'])==8
 if not all(n.get('cleanup',{}).get('owned_remaining')==0 for n in result['nodes']):
  print(json.dumps(result,separators=(',',':')));raise SystemExit(1)
 relocation=json.loads((Path.cwd()/'small-bs-opt-node1-relocation.json').read_text())
 assert relocation['runtime_root']=='/dev/shm/small-bs-opt-e5b6781b-node1'
 assert len(relocation['packages'])==3 and all(p['import_ok'] for p in relocation['packages'])
 relocated=load('relocated_benchmark',Path(__file__).with_name('relocate_run.py'))
 runner=relocated.configured_runner()
 # Match the assignment prefix, which remains valid when TMPDIR/TMP/TEMP are supplied.
 old="SUPERVISOR.split('env=dict(os.environ)')[0]"
 new="SUPERVISOR.split('env=dict(os.environ')[0]"
 assert runner.engine.HOST.count(old)==1,'STOP_BRANCH_ANCHOR_CHANGED'
 runner.engine.HOST=runner.engine.HOST.replace(old,new)
 prefix=runner.engine.SUPERVISOR.split('env=dict(os.environ')[0]
 assert 'def cleanup():' in prefix and 'subprocess.Popen' not in prefix
 compile(prefix+'\ncleanup()\n','stop-owned-workers','exec')
 compile(runner.engine.HOST,'corrected-host-supervisor','exec')
 runner.main()

if __name__=='__main__':main()
