"""Set the next launch gate and inspect the stopped driver without starting NPU work."""
import argparse
import importlib.util
import json
from pathlib import Path
import sys

REMOTE = r'''
import concurrent.futures,json,pathlib,subprocess
def one(node):
    code = 'RUN='+repr(RUN)+'\nLABEL='+repr(LABEL)+'\nNODE='+str(node)+'\n'+HOST
    p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.'+str(57+node),'python3 -'],input=code,text=True,capture_output=True,timeout=35)
    assert p.returncode==0, 'LOG_QUERY_FAILED_NODE_'+str(node)
    return json.loads(p.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool: rows=list(pool.map(one,range(8)))
print(json.dumps({'nodes':rows}))
'''
HOST = r'''
import collections,json,pathlib
root=pathlib.Path('/dev/shm')/(RUN+'-node'+str(NODE))/LABEL
p=root/'worker.log'
lines=p.read_text(errors='replace').splitlines() if p.exists() else []
errors=[s[:600] for s in lines if any(t in s for t in ['RuntimeError:','AssertionError:','ProcessExitedException:','ValueError:','Config_Error'])]
paths={}
for pattern in ['rank*.json','progress-rank*.json']:
 for path in root.glob(pattern):
  record=json.loads(path.read_text());rank=record['rank']
  if rank not in paths or path.stat().st_mtime>paths[rank].stat().st_mtime:paths[rank]=path
records=[json.loads(path.read_text()) for path in paths.values()]
stages=dict(collections.Counter(r.get('stage','unknown') for r in records))
keys=sorted({(c['group'],c['bs']) for r in records for c in r.get('cases',[])})
audit=root/'cleanup-events.jsonl'
events=[json.loads(s) for s in audit.read_text().splitlines() if s.strip()] if audit.exists() else []
cleanup=dict(collections.Counter((e['reason']+':signal'+str(e['signal'])) for e in events))
retry_errors=sorted({e['error'] for r in records for e in r.get('timing_retries',[])})
print(json.dumps({'node':NODE,'log_exists':p.exists(),'log_bytes':p.stat().st_size if p.exists() else None,'errors':([errors[0],errors[-1]] if errors else []),'tail':[s[:160] for s in lines[-2:]],'record_stages':stages,'case_keys':keys,'record_count':len(records),'cleanup_events':cleanup,'elapsed_seconds_max':max([r.get('elapsed_seconds',0) for r in records],default=None),'timing_retry_count':sum(len(r.get('timing_retries',[])) for r in records),'timing_retry_errors':retry_errors[:2]}))
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text())
    root=Path.cwd();here=Path(__file__).resolve().parent
    iteration=args.get('subject_iteration',3)
    assert iteration in [3,4,5,7,8,9]
    expected={3:'4e1dae546cfcd2a3bf580670bc8faa99e68243b0',4:'c660fb33e82d1e831198e1e92346aadf8d0ba0b3',5:'815e6a10593c622837181980fc63f245a1898a6b',7:'041be45649708240de674c01b2ab5bea276a0eea',8:'c4f58ad3b02d2c5c37b08288d00cf67336ac7158',9:'3f001ea6332e5ed60e75a6d7854c0fe5b3557f54'}
    execution=root/'runs/combine-slice-run'/str(iteration)/'execution'
    identity=json.loads((execution/'script-source.json').read_text())
    assert identity['commit']==expected[iteration]
    driver=json.loads((execution/'execution.json').read_text())
    assert driver['status']=='EXITED' and driver['exit_code']==1
    control=dict(stable_idle_seconds=5,user_requested=True,requires_fresh_idle_check=True)
    (root/'combine-slice-control.json').write_text(json.dumps(control))
    report=json.loads((root/'combine-slice-full.json').read_text())
    last=report['last_attempt'];run=last['run_id']
    prefixes={3:'resume2',4:'idle5',5:'idle5-r2',7:'observe-r2',8:'clock-retry',9:'after-probe'}
    assert run.startswith('combine-slice-e5b6781b-20261215-'+prefixes[iteration]+'-a')
    worker=last['workers'][-1];label=worker.get('label')
    if label is None:
        label=worker['session']+'_a'+run.rsplit('-a',1)[1]
    sys.path.insert(0,str(here))
    spec=importlib.util.spec_from_file_location('idle5_diagnostic_runner',here/'run.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    code='RUN='+repr(run)+'\nLABEL='+repr(label)+'\nHOST='+repr(HOST)+'\n'+REMOTE
    logs=module.invoke(args,code,60)
    audits={3:'combine-slice-run-resume2-audit',4:'combine-slice-idle5-audit',5:'combine-slice-idle5-r2-audit',7:'combine-slice-observe-r2-audit',8:'combine-slice-clock-retry-audit',9:'combine-slice-after-probe-audit'}
    logcheck=root/audits[iteration]/(run+'-logs.json')
    result=dict(tests_started=False,new_npu_work=False,stable_idle_seconds=5,driver=driver,
                state=report['state'],completed_sessions=report['completed_sessions'],
                results=[{k:r[k] for k in ['group','bs','p50_us','correctness'] if k in r} for r in report['results']],
                workers=last['workers'],worker_logs=logs['nodes'],npu_window_seconds=last.get('npu_window_seconds'),
                log_checks=json.loads(logcheck.read_text()) if logcheck.exists() else None)
    (root/f'combine-slice-iteration{iteration}-diagnostic.json').write_text(json.dumps(result))
    result['workers']=[dict(session=w['session'],label=w['label'],nodes=[
        dict(**{k:n[k] for k in ['node','rc','owned_remaining','monitor_policy'] if k in n},
             interference_detected=bool(n.get('interference') or n.get('interference_events')),
             interference_event_count=len(n.get('interference_events',[]))) for n in w['nodes']]) for w in result['workers']]
    encoded=json.dumps(result,separators=(',',':'))
    if len(encoded.encode())>=16000:
        for node in result['worker_logs']:
            node['errors']=list(dict.fromkeys(node.get('errors',[])))[:1]
            node.pop('tail',None)
            node['timing_retry_errors']=node.get('timing_retry_errors',[])[:1]
        encoded=json.dumps(result,separators=(',',':'))
    assert len(encoded.encode())<16000
    print(encoded)


if __name__=='__main__':main()
