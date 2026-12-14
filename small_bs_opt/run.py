"""Run the new matrix with the established EP64 measurement and cleanup implementation."""
import argparse
import json
from pathlib import Path
import re
import shlex
import sys
import tempfile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'hybrid_bench'))
import run as engine
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'mega_env'))
from pod_probe import run_jump

MAIN='d488218ad678a81497a6422849d03894a1886b1c'
PULL4='cb8f76b5e5bcb9dd8de8a424822c9acbc7a3a2a6'
OPT='39dac28a1a700f1eef4174b4a7b718de447ccb01'
MATRIX={
 1:[('main','main',MAIN,{}),('pull4','pull4',PULL4,{})],
 2:[('opt_default','candidate',OPT,{}),('opt_no_inplace','candidate',OPT,{'DG_INPLACE_HYBRID_CROSS_MEM_N19':'0'})],
 3:[('opt_no_pre','candidate',OPT,{'DG_PRE_REDUCE_BEFORE_SHARED':'0'}),('main_anchor','main',MAIN,{})],
 4:[('opt_pull8','candidate',OPT,{'DG_LL_PULL_STAGES':'8'})],
}

def jump_source():
 source=engine.JUMP.replace('hybrid-e5b6781b','small-bs-opt-e5b6781b')
 lines=source.splitlines();matches=[i for i,line in enumerate(lines) if line.startswith('  matrix={1:')]
 assert len(matches)==1,'UNEXPECTED_ENGINE_MATRIX'
 lines[matches[0]]='  matrix='+repr(MATRIX)
 source='\n'.join(lines)+'\n'
 source=source.replace('45900+BATCH*10+number','47100+BATCH*10+number')
 marker="report={'batch':BATCH"
 offset=source.index(marker)
 registry="controller=cache/(RUN_ID+'-controller-batch'+str(BATCH)+'.json')\ncontroller.write_text(json.dumps({'run_id':RUN_ID,'batch':BATCH,'pid':__import__('os').getpid(),'start_time':pathlib.Path('/proc/self/stat').read_text().rsplit(')',1)[1].split()[19],'state':'WAITING_IDLE'}))\n"
 source=source[:offset]+registry+source[offset:]
 source=source.replace("report['started_npu']=True;window_end", "controller.write_text(json.dumps({'run_id':RUN_ID,'batch':BATCH,'pid':__import__('os').getpid(),'state':'NPU_RUNNING'}));report['started_npu']=True;window_end")
 source=source.replace("print(json.dumps(report,separators=(',',':')))","controller.write_text(json.dumps({'run_id':RUN_ID,'batch':BATCH,'pid':__import__('os').getpid(),'state':report.get('state'),'terminal':True}));print(json.dumps(report,separators=(',',':')))")
 compile(source,'small-bs-opt-jump','exec')
 return source

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
 args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
 batch=args.pop('batch');run_id=args.pop('run_id')
 assert batch in MATRIX and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,79}',run_id)
 code='BATCH='+str(batch)+'\nRUN_ID='+repr(run_id)+'\nNPU_SOURCE='+repr(engine.NPU_SOURCE)+'\nSUPERVISOR='+repr(engine.SUPERVISOR)+'\nHOST='+repr(engine.HOST)+'\nCOLLECT='+repr(engine.COLLECT)+'\n'+jump_source()
 command=shlex.join(['env','MEGAMOE_CONTROLLER_RUN_ID='+run_id,'MEGAMOE_CONTROLLER_BATCH='+str(batch),'python3','-'])
 with tempfile.TemporaryFile() as stream:
  stream.write(code.encode());stream.seek(0)
  result=json.loads(run_jump(args,command,input_file=stream,timeout=4500))
 (Path.cwd()/('small-bs-opt-run-batch'+str(batch)+'.json')).write_text(json.dumps(result))
 print(json.dumps(result,separators=(',',':')))
 if result.get('state') not in ('BATCH_COMPLETE','WAITING_IDLE_WINDOW_ENDED','FRESH_GATE_NOT_IDLE'):raise SystemExit(1)

if __name__=='__main__':main()
