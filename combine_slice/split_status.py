"""Read saved split-queue status and live worker stages without starting tests."""
import argparse
import importlib.util
import json
from pathlib import Path
import sys

HOST=r'''
import collections,json,pathlib
base=pathlib.Path('/dev/shm')/(RUN+'-node'+str(NODE))/LABEL
records=[json.loads(p.read_text()) for p in base.glob('rank*.json')]
print(json.dumps(dict(node=NODE,record_count=len(records),stages=dict(collections.Counter(r.get('stage','unknown') for r in records)),
                     completed_keys=sorted({(c['group'],c['bs']) for r in records for c in r.get('cases',[])}),
                     complete_ranks=sum(bool(r.get('complete')) for r in records))))
'''
REMOTE=r'''
import concurrent.futures,json,pathlib,subprocess
cache=pathlib.Path('/tmp/combine-slice-e5b6781b-run')
def read(name):
 p=cache/name
 return json.loads(p.read_text()) if p.exists() else {}
cp=read(RUN+'.json');controller=read(RUN+'-controller.json')
result=dict(controller=controller,checkpoint={k:cp.get(k) for k in ['state','started_npu','stable_idle_seconds','idle_wait_seconds','npu_window_seconds']},results_available=len(cp.get('results',[])))
if cp.get('state','').startswith('NPU_RUNNING_'):
 label=JOB['id']+'_a'+str(ATTEMPT)
 def one(node):
  code='RUN='+repr(RUN)+'\nLABEL='+repr(label)+'\nNODE='+str(node)+'\n'+HOST
  p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.'+str(57+node),'python3 -'],input=code,text=True,capture_output=True,timeout=25)
  return json.loads(p.stdout) if p.returncode==0 else dict(node=node,query_failed=True)
 with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:result['worker_progress']=list(pool.map(one,range(8)))
print(json.dumps(result))
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text());root=Path.cwd();here=Path(__file__).resolve().parent
    iteration=args.get('subject_iteration',1);assert iteration in [1,2]
    execution=root/'runs/combine-slice-split-run'/str(iteration)/'execution'
    expected='aa6d98dd1053a631aa4d91505ab9215dfa7ecdcc' if iteration==1 else args['expected_commit']
    assert json.loads((execution/'script-source.json').read_text())['commit']==expected
    driver=json.loads((execution/'execution.json').read_text())
    path=root/'combine-slice-split-full.json';report=json.loads(path.read_text()) if path.exists() else {}
    fields=['group','bs','p50_us','p95_us','batch_mean_max_rank_us','correctness','bitwise_reference','max_diff','urma_rows_correct','interference_detected']
    result=dict(read_only=True,tests_started=False,driver=driver,state=report.get('state','PREPARING'),
                completed_keys=report.get('completed_keys',[]),failed_jobs=report.get('failed_jobs',[]),
                pending_jobs=[j['id'] for j in report.get('pending_jobs',[])],
                results=[{k:r[k] for k in fields if k in r} for r in report.get('results',[])],
                last_attempts=report.get('attempts',[])[-6:])
    active=root/('combine-slice-split-audit' if iteration==1 else 'combine-slice-split-resume1-audit')/'active.json'
    if active.exists():
        current=json.loads(active.read_text());result['active']=current
        sys.path.insert(0,str(here));spec=importlib.util.spec_from_file_location('slice_split_status_helpers',here/'run.py')
        helper=importlib.util.module_from_spec(spec);spec.loader.exec_module(helper)
        code='RUN='+repr(current['run_id'])+'\nJOB='+repr(current['job'])+'\nATTEMPT='+str(current['attempt'])+'\nHOST='+repr(HOST)+'\n'+REMOTE
        result['remote']=helper.invoke(args,code,45)
    if driver.get('exit_code') not in [None,0]:
        p=execution/'stderr.log';result['driver_errors']=[s[:400] for s in p.read_text(errors='replace').splitlines()[-5:]] if p.exists() else []
    (root/'combine-slice-split-status.json').write_text(json.dumps(result))
    encoded=json.dumps(result,separators=(',',':'));assert len(encoded.encode())<16000;print(encoded)


if __name__=='__main__':main()
