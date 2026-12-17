"""Read the failed ABBA execution's saved events; never rerun a test."""
import argparse
import json
from pathlib import Path
import shlex

import abba_pushonly as abba
import tilexr1216_ep16 as driver
from preload_build import OPTS


def saved_node_cases(phase,nodes):
    source='''import json,pathlib,re
root=pathlib.Path('/home/cyj/combine32-compare')
case='sentinel-16p-bs256-pushonlyabba1217-tokenmajor-'+phase+'-mte'
folder=root/case/('node'+str(node_rank))
logs=[]
for path in (folder/'run.log',root/'logs'/(case+'-node'+str(node_rank)+'.log')):
 if not path.is_file():continue
 with path.open('rb') as stream:
  stream.seek(max(0,path.stat().st_size-65536));text=stream.read().decode(errors='replace')
 selected=[line[:400] for line in text.splitlines() if re.search(r'ProcessExitedException|ProcessRaisedException|AssertionError|RuntimeError|ABBA_.*FAILED|Terminating process|Sending process|SIGTERM|signal|Error:',line)]
 logs.append(dict(name=path.name,bytes=path.stat().st_size,terminal_lines=selected[-4:]))
print(json.dumps(dict(node=node,case_directory_exists=folder.is_dir(),
 exit=(folder/'exit').read_text().strip() if (folder/'exit').is_file() else None,
 rank_records=len(list(folder.glob('rank[0-9][0-9].json'))),
 captures=len(list(folder.glob('rank*-abba*-phase.npy'))),logs=logs)),flush=True)
'''
    program='import concurrent.futures as cf,json,shlex,subprocess as sp\nopts='+repr(OPTS)+'\nsource='+repr(source)+'\nnodes='+repr(nodes)+'\nphase='+repr(phase)+'\n'
    program+='''def one(node):
 code='node='+str(node)+'\\nnode_rank='+str(nodes.index(node))+'\\nphase='+repr(phase)+'\\n'+source
 r=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c '+shlex.quote(code)],capture_output=True,text=True,timeout=45)
 rows=[json.loads(line) for line in r.stdout.splitlines() if line.startswith('{')]
 assert r.returncode==0 and len(rows)==1,'SAVED_NODE_CASE_QUERY_FAILED'
 return rows[0]
with cf.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(one,nodes))
print(json.dumps(dict(stage='ABBA_SAVED_NODE_CASES',nodes=rows)),flush=True)
'''
    code,rows=driver.relay('python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())'),source=program,
                            timeout=60,label=phase+'-saved-node-cases')
    assert code==0 and len(rows)==1
    return rows[0]['nodes']


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--args-file',type=Path)
    args=parser.parse_args()
    params=json.loads(args.args_file.read_text(encoding='utf-8')) if args.args_file else {}
    assert set(params)<={'phase'}
    phase=params.get('phase','perf')
    assert phase in ('perf','profile')
    driver.OUTPUT = abba.OUTPUT
    events = []
    patterns=(('setup-*.log',) if phase=='perf' else ())+(phase+'-run-*.log',phase+'-retry02-run-*.log',phase+'-parallel03-run-*.log',phase+'-wait20m-run-*.log')
    for pattern in patterns:
        for path in sorted(abba.OUTPUT.glob(pattern)):
            selected = []
            for line in path.read_text(encoding='utf-8-sig',errors='replace').splitlines():
                if not line.startswith('{'):
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if row.get('stage') in ('EP16_FOUR_NODE_RECIPE_READY','ABBA_DEVICE_PREFLIGHT',
                        'EP16_NODES_SELECTED','EP16_CASE_FAILED','ABBA_CONTROLLER_ERROR','ABBA_RETRY_CONTROLLER_ERROR','ABBA_PARALLEL_CONTROLLER_ERROR',
                        'EP16_WAITING_FOR_IDLE','EP16_BATCH_LIMIT','EP16_COORDINATOR_ALREADY_RUNNING'):
                    selected.append(row)
            events.append(dict(file=path.name,events=selected[-5:]))
    saved = abba.progress(phase)
    result = dict(stage='ABBA_SAVED_EXECUTION_DIAGNOSIS',phase=phase,new_npu_tests=0,tests_reexecuted=False,
        setup_receipt_exists=(abba.OUTPUT/'setup-receipt.json').is_file(),state=saved,logs=events)
    if phase=='profile':result['node_cases']=saved_node_cases(phase,saved['nodes'] or [65,66])
    text = json.dumps(result,separators=(',',':'))
    assert len(text.encode('utf-8')) < 45000
    print(text,flush=True)
    return 0


if __name__=='__main__':
    raise SystemExit(main())
