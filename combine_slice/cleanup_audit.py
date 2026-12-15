"""Read signal audit events for the stopped candidate attempt; no process mutations."""
import argparse
import importlib.util
import json
from pathlib import Path
import sys

HOST=r'''
import collections,json,pathlib
base=pathlib.Path('/dev/shm')/(RUN+'-node'+str(NODE))/LABEL
p=base/'cleanup-events.jsonl'
events=[json.loads(line) for line in p.read_text().splitlines() if line.strip()] if p.exists() else []
log=base/'worker.log';text=log.read_text(errors='replace') if log.exists() else ''
print(json.dumps({'node':NODE,'audit_exists':p.exists(),'events':len(events),'reasons':dict(collections.Counter(e['reason'] for e in events)),
                  'signals':dict(collections.Counter(str(e['signal']) for e in events)),
                  'first_event_epoch':min([e['at_epoch'] for e in events],default=None),
                  'last_event_epoch':max([e['at_epoch'] for e in events],default=None),
                  'shutdown_trace':text[-2000:] if 'KeyboardInterrupt' in text else None}))
'''
REMOTE=r'''
import concurrent.futures,json,subprocess
def one(node):
 code='RUN='+repr(RUN)+'\nLABEL='+repr(LABEL)+'\nNODE='+str(node)+'\n'+HOST
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.'+str(57+node),'python3 -'],input=code,text=True,capture_output=True,timeout=25)
 assert p.returncode==0,'AUDIT_READ_FAILED_NODE_'+str(node)
 return json.loads(p.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(one,range(8)))
print(json.dumps({'nodes':rows}))
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text());root=Path.cwd();here=Path(__file__).resolve().parent
    execution=root/'runs/combine-slice-run/5/execution'
    assert json.loads((execution/'script-source.json').read_text())['commit']=='815e6a10593c622837181980fc63f245a1898a6b'
    driver=json.loads((execution/'execution.json').read_text());assert driver['status']=='EXITED' and driver['exit_code']==1
    report=json.loads((root/'combine-slice-full.json').read_text());last=report['last_attempt']
    assert last['run_id']=='combine-slice-e5b6781b-20261215-idle5-r2-a7'
    workers=last['workers'][-1];assert workers['label']=='candidate_a7'
    assert len(workers['nodes'])==8 and all(n.get('owned_remaining')==0 for n in workers['nodes'])
    sys.path.insert(0,str(here));spec=importlib.util.spec_from_file_location('slice_audit_runner',here/'run.py')
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
    result=m.invoke(args,'RUN='+repr(last['run_id'])+'\nLABEL='+repr(workers['label'])+'\nHOST='+repr(HOST)+'\n'+REMOTE,45)
    result.update(read_only=True,tests_started=False,run_id=last['run_id'],all_owned_remaining_zero=True)
    (root/'combine-slice-iteration5-cleanup-audit.json').write_text(json.dumps(result))
    encoded=json.dumps(result,separators=(',',':'));assert len(encoded.encode())<12000;print(encoded)


if __name__=='__main__':main()
