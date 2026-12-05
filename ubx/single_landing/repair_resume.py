"""Repair the Python exporter, recover BS32 records, and continue the requested matrix."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
cfg=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
scripts=Path(__file__).resolve().parent
state=Path('single-repair-state.json')
def invoke(stage,entry,args,timeout):
 state.write_text(json.dumps({'stage':stage,'status':'RUNNING'}),encoding='utf-8')
 argfile=Path('single-repair-'+stage+'-args.json');argfile.write_text(json.dumps(args),encoding='utf-8')
 with Path('single-repair-'+stage+'.stdout').open('wb') as out,Path('single-repair-'+stage+'.stderr').open('wb') as err:
  p=subprocess.run([sys.executable,str(scripts/entry),'--args-file',str(argfile.resolve())],stdout=out,stderr=err,timeout=timeout)
 if p.returncode:
  state.write_text(json.dumps({'stage':stage,'status':'FAILED','exit':p.returncode}),encoding='utf-8')
  raise SystemExit(p.returncode)
invoke('update','update_export.py',{'revision':cfg['harness_revision']},300)
invoke('recover-bs32','run_case.py',{'bs':32,'attempt':4,'recover':True},900)
state.write_text(json.dumps({'stage':'matrix','status':'RUNNING'}),encoding='utf-8')
args=Path('single-repaired-matrix-args.json');args.write_text(json.dumps({'batches':[32,64,128,256]}),encoding='utf-8')
p=subprocess.run([sys.executable,str(scripts/'matrix.py'),'--args-file',str(args.resolve())],timeout=4800)
state.write_text(json.dumps({'stage':'matrix','status':'EXITED','exit':p.returncode}),encoding='utf-8')
raise SystemExit(p.returncode)
