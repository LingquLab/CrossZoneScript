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
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(node,range(8)))
print(json.dumps({'run_id':RUN,'label':LABEL,'read_only':True,'nodes':rows},separators=(',',':')))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
 args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'));run=args.pop('run_id');label=args.pop('label')
 assert label in ['main','parent','candidate_off','candidate_local','candidate_default','main_anchor']
 code='RUN='+repr(run)+'\nLABEL='+repr(label)+'\nCONTAINER='+repr(CONTAINER)+'\n'+JUMP
 with tempfile.TemporaryFile() as stream:
  stream.write(code.encode());stream.seek(0)
  result=json.loads(run_jump(args,'python3 -',input_file=stream,timeout=50))
 (Path.cwd()/('hybrid-'+label+'-diagnostic.json')).write_text(json.dumps(result))
 print(json.dumps(result,separators=(',',':')))
if __name__=='__main__':main()
