"""Read the current controller and per-rank stages without launching tests."""
import argparse
import importlib.util
import json
from pathlib import Path
import sys

HOST = r'''
import collections,json,pathlib,time
base=pathlib.Path('/dev/shm')/(RUN+'-node'+str(NODE))/LABEL
records=[]
for pattern in ['rank*.json','progress-rank*.json']:
 for p in base.glob(pattern):
  try:records.append(json.loads(p.read_text()))
  except (OSError,ValueError):pass
print(json.dumps({'node':NODE,'records':len(records),'stages':dict(collections.Counter(r.get('stage','unknown') for r in records)),
                  'case_keys':sorted({(c['group'],c['bs']) for r in records for c in r.get('cases',[])}),
                  'completed_ranks':sum(bool(r.get('complete')) for r in records),
                  'elapsed_seconds_max':max([r.get('elapsed_seconds',0) for r in records],default=None)}))
'''
REMOTE = r'''
import concurrent.futures,json,pathlib,subprocess,time
cache=pathlib.Path('/tmp/combine-slice-e5b6781b-run')
def read(name):
 p=cache/name
 return json.loads(p.read_text()) if p.exists() else {}
cp=read(RUN+'.json');controller=read(RUN+'-controller.json')
state=cp.get('state','')
session=state.removeprefix('NPU_RUNNING_') if state.startswith('NPU_RUNNING_') else None
result={'read_only':True,'tests_started':False,'controller':controller,'checkpoint':{k:cp.get(k) for k in ['run_id','state','started_npu','stable_idle_seconds','completed_sessions','idle_wait_seconds','npu_window_seconds']},'checkpoint_result_count':len(cp.get('results',[]))}
if session in ['main_before','candidate','main_after']:
 label=session+'_a'+RUN.rsplit('-a',1)[1]
 def one(node):
  code='RUN='+repr(RUN)+'\nLABEL='+repr(label)+'\nNODE='+str(node)+'\n'+HOST
  p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.'+str(57+node),'python3 -'],input=code,text=True,capture_output=True,timeout=25)
  return json.loads(p.stdout) if p.returncode==0 else {'node':node,'query_failed':True}
 with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:result['worker_progress']=list(pool.map(one,range(8)))
print(json.dumps(result))
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text())
    root=Path.cwd();here=Path(__file__).resolve().parent
    execution=root/'runs/combine-slice-run/5/execution'
    assert json.loads((execution/'script-source.json').read_text())['commit']=='815e6a10593c622837181980fc63f245a1898a6b'
    driver=json.loads((execution/'execution.json').read_text())
    report=json.loads((root/'combine-slice-full.json').read_text())
    active=json.loads((root/'combine-slice-idle5-r2-audit/active.json').read_text())
    sys.path.insert(0,str(here))
    spec=importlib.util.spec_from_file_location('slice_status_runner',here/'run.py')
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
    remote=m.invoke(args,'RUN='+repr(active['run_id'])+'\nHOST='+repr(HOST)+'\n'+REMOTE,45)
    fields=['group','bs','p50_us','p95_us','batch_mean_max_rank_us','correctness','bitwise_reference','max_diff','urma_rows_correct']
    result=dict(read_only=True,tests_started=False,driver=driver,state=report['state'],stable_idle_seconds=5,
                completed_sessions=report['completed_sessions'],active=active,last_attempts=report['attempts'][-8:],
                results=[{k:r[k] for k in fields if k in r} for r in report['results']],remote=remote)
    (root/'combine-slice-iteration5-status.json').write_text(json.dumps(result))
    encoded=json.dumps(result,separators=(',',':'));assert len(encoded.encode())<16000
    print(encoded)


if __name__=='__main__':main()
