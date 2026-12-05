"""Release current NPU work, wait for the prior matrix to exit, then resume cases."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import time

parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
cfg=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
scripts=Path(__file__).resolve().parent
with Path('single-resume-cleanup.stdout').open('wb') as out,Path('single-resume-cleanup.stderr').open('wb') as err:
 p=subprocess.run([sys.executable,str(scripts/'cleanup.py')],stdout=out,stderr=err,timeout=90)
assert p.returncode==0,'Inspect the cleanup receipt'
prior=Path('runs/ep32-single-matrix/1/execution/execution.json')
deadline=time.monotonic()+60
while True:
 old=json.loads(prior.read_text()) if prior.is_file() else {}
 if old.get('status')=='EXITED':break
 assert time.monotonic()<deadline,'Previous matrix has not exited; no new test was started'
 time.sleep(1)
cfg['cleanup']=False
args=Path('single-resume-matrix-args.json');args.write_text(json.dumps(cfg),encoding='utf-8')
p=subprocess.run([sys.executable,str(scripts/'matrix.py'),'--args-file',str(args.resolve())],timeout=5800)
raise SystemExit(p.returncode)
