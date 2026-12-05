"""Run the four authorized batch sizes serially and collect each successful case."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
cfg=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
state=json.loads(Path('single-active-state.json').read_text())
batches=cfg.get('batches',[32,64,128,256])
assert batches and len(set(batches))==len(batches) and all(bs in (32,64,128,256) for bs in batches)
script=Path(__file__).resolve().parent
record={'revision':state['revision'],'status':'RUNNING','cases':[]}
status=Path('single-matrix-state.json')
def save(): status.write_text(json.dumps(record),encoding='utf-8')
def invoke(name,entry,arguments,timeout):
 args=Path(name+'-args.json');args.write_text(json.dumps(arguments),encoding='utf-8')
 with Path(name+'.stdout').open('wb') as out,Path(name+'.stderr').open('wb') as err:
  p=subprocess.run([sys.executable,str(script/entry),'--args-file',str(args.resolve())],stdout=out,stderr=err,timeout=timeout)
 assert p.returncode==0,'Inspect '+name+' receipts and logs before repeating the action'
try:
 if cfg.get('cleanup',False):
  record['stage']='cleanup';save()
  invoke('single-matrix-cleanup','cleanup.py',{},120)
 for bs in batches:
  record['stage']='run-bs'+str(bs);save()
  success=Path(f'single-bs{bs}-success.json')
  if success.is_file():
   previous=json.loads(success.read_text());assert previous['revision']==state['revision']
  else:
   attempt=cfg.get('attempts',{}).get(str(bs),1)
   invoke(f'single-matrix-bs{bs}','run_case.py',{'bs':bs,'attempt':attempt},1050)
  record['stage']='collect-bs'+str(bs);save()
  summary=Path('ep32-single-results')/state['revision']/f'bs{bs}'/'verified-summary.json'
  if not summary.is_file(): invoke(f'single-matrix-collect-bs{bs}','collect_case.py',{'bs':bs},420)
  result=json.loads(summary.read_text())
  assert result['passed'] and result['revision']==state['revision'] and result['bs']==bs
  record['cases'].append({k:result[k] for k in ('bs','warmup','measured','rank_rounds','trace_count','last_trace_round','slowest_rank','global_model_span','rank_entry_skew','acl','rank_stats','collection','matching_device_binaries')})
  save()
 record.update(status='EXITED',stage='complete');save()
 print(json.dumps(record,separators=(',',':')))
except Exception as error:
 record.update(status='FAILED',error=str(error));save()
 print(json.dumps(record,separators=(',',':')))
 raise SystemExit(1)
