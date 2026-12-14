"""Read bounded diagnostics and result counts from one existing benchmark group."""
import argparse
import json
from pathlib import Path
import sys
import tempfile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'mega_env'))
from pod_probe import run_jump

CONTAINER=r'''
import json,pathlib,re
root=pathlib.Path('/dev/shm')/(RUN+'-node'+str(INDEX))/LABEL
path=root/'worker.log'
result={'node':INDEX,'label':LABEL,'log_exists':path.is_file(),'rank_results':len(list(root.glob('rank*.json')))}
if path.is_file():
 with path.open('rb') as f:
  f.seek(max(0,path.stat().st_size-32000));raw=f.read().decode('utf-8',errors='replace')
 lines=raw.splitlines()
 selected=[line for line in lines if re.search(r'error:|Error:|Exception:|AssertionError|SIG[A-Z]+|failed|diff=|max_diff=|\bstatic_assert\b',line,re.I)]
 # Never return compiler command lines or whole generated sources.
 result['diagnostic_lines']=[re.sub(r'[<>|&$`]', ' ',line)[:500] for line in selected][-7:]
 result['traceback_frames']=[line.strip()[:300] for line in lines if re.match(r'\s*File "',line)][-5:]
 result['log_bytes']=path.stat().st_size
 for p in list(root.glob('rank*.json'))[:1]:
  data=json.loads(p.read_text());result['completed_bs']=[c['bs'] for c in data.get('cases',[])]
print(json.dumps(result))
'''
JUMP=r'''
import concurrent.futures,json,subprocess
def node(i):
 source='INDEX='+str(i)+'\nRUN='+repr(RUN)+'\nLABEL='+repr(LABEL)+'\n'+CONTAINER
 try:
  p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.'+str(57+i),'docker exec -i deepep_test python3 -'],input=source,text=True,capture_output=True,timeout=30)
  return json.loads(p.stdout) if p.returncode==0 else {'node':i,'rc':p.returncode}
 except Exception as e:return {'node':i,'error_type':type(e).__name__}
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(node,[0,1]))
print(json.dumps({'run_id':RUN,'label':LABEL,'read_only':True,'nodes':rows},separators=(',',':')))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
 args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'));run=args.pop('run_id');label=args.pop('label')
 assert run=='startup-opt-e5b6781b-20261214-1' and label=='startup_default_retry1'
 code='RUN='+repr(run)+'\nLABEL='+repr(label)+'\nCONTAINER='+repr(CONTAINER)+'\n'+JUMP
 with tempfile.TemporaryFile() as stream:
  stream.write(code.encode());stream.seek(0)
  result=json.loads(run_jump(args,'python3 -',input_file=stream,timeout=50))
 local={}
 for name in ['small-bs-opt-run-batch1.json','startup-opt-deploy-report.json']:
  path=Path.cwd()/name
  if path.is_file():
   saved=json.loads(path.read_text())
   local[name]={k:saved[k] for k in ['run_id','state','ready','started_npu','idle_polls','idle_wait_seconds','npu_window_seconds'] if k in saved}
   if 'results' in saved:local[name]['results']=[{k:r[k] for k in ['label','bs','p50_us','correctness'] if k in r} for r in saved['results']]
   if 'workers' in saved:local[name]['workers']=[{'label':w['label'],'nodes':[{k:n[k] for k in ['node','rc','owned_remaining','error_type','interference','interference_evidence'] if k in n} for n in w['nodes']]} for w in saved['workers']]
 import re
 for name in ['stdout.log','stderr.log']:
  path=Path.cwd()/'runs/startup-opt-batch1/3/execution'/name
  text=path.read_text(errors='replace') if path.is_file() else ''
  local[name]={'bytes':len(text.encode()),'exceptions':[line[:300] for line in text.splitlines() if re.match(r'^(?:AssertionError|RuntimeError|NameError|KeyError|TypeError|ValueError|SyntaxError|FileExistsError|FileNotFoundError):',line)][-3:]}
 result['saved']=local
 (Path.cwd()/'startup-opt-default-retry1-diagnostic.json').write_text(json.dumps(result))
 print(json.dumps(result,separators=(',',':')))
if __name__=='__main__':main()
