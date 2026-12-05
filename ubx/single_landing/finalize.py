"""Finalize phase labels and trace hashes using the completed hardware records."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
cfg=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
previous=json.loads(Path('single-matrix-state.json').read_text())
assert previous['status']=='EXITED' and previous['stage']=='complete'
assert [c['bs'] for c in previous['cases']]==[32,64,128,256]
scripts=Path(__file__).resolve().parent
record={'revision':previous['revision'],'test_harness_revision':cfg['harness_revision'],'cases':[],'status':'RUNNING'}
status=Path('single-final-state.json')
def invoke(stage,entry,args,timeout):
 record['stage']=stage;status.write_text(json.dumps(record),encoding='utf-8')
 f=Path('single-final-'+stage+'-args.json');f.write_text(json.dumps(args),encoding='utf-8')
 with Path('single-final-'+stage+'.stdout').open('wb') as out,Path('single-final-'+stage+'.stderr').open('wb') as err:
  p=subprocess.run([sys.executable,str(scripts/entry),'--args-file',str(f.resolve())],stdout=out,stderr=err,timeout=timeout)
 assert p.returncode==0,'Read single-final-'+stage+' logs before repeating the action'
try:
 invoke('update','update_export.py',{'revision':cfg['harness_revision']},300)
 for case in previous['cases']:
  bs=case['bs'];attempt=4 if bs==32 else 1
  invoke(f'export-bs{bs}','run_case.py',{'bs':bs,'attempt':attempt,'recover':True,'recovery_number':2},900)
  invoke(f'collect-bs{bs}','collect_case.py',{'bs':bs},420)
  path=Path('ep32-single-results')/record['revision']/f'bs{bs}'/'verified-summary.json'
  result=json.loads(path.read_text())
  assert result['passed'] and result['slowest_rank']==case['slowest_rank']
  record['cases'].append({k:result[k] for k in ('bs','warmup','measured','rank_rounds','trace_count','last_trace_round','slowest_rank','global_model_span','rank_entry_skew','acl','rank_stats','collection','matching_device_binaries')})
  status.write_text(json.dumps(record),encoding='utf-8')
 record.update(status='EXITED',stage='complete');status.write_text(json.dumps(record),encoding='utf-8')
 print(json.dumps(record,separators=(',',':')))
except Exception as error:
 record.update(status='FAILED',error=str(error));status.write_text(json.dumps(record),encoding='utf-8')
 print(json.dumps(record,separators=(',',':')))
 raise SystemExit(1)
