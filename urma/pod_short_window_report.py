"""汇总最近一次短时运行的逐例结果和日志位置，不执行NPU用例。"""
import argparse
import json
from pathlib import Path
from pod_transport import PodTransport

REMOTE=r'''
import json,pathlib,re
root=pathlib.Path('/opt/tilexr-comm-nightly-86d5');state=root/'state'
cfg=json.loads((root/'cluster.json').read_text())
ready=state/('dispatch-nightly-ready-'+cfg['revision'][:12])
run=json.loads((ready/'current-run.json').read_text())['run_id'];assert re.fullmatch('[A-Za-z0-9_.-]{1,60}',run)
report={'node':0,'run_id':run,'deployment_id':cfg['deployment_id'],'scope':'read saved cases only; no NPU operation','suites':[]}
for suffix in ('-d','-b'):
 path=state/('dispatch-nightly-'+run+suffix)/'summary.json'
 if not path.is_file():continue
 data=json.loads(path.read_text())
 row={k:data.get(k) for k in ('run_id','status','reason','cases_passed','cases_failed','cases_pending')}
 row['cleanup_confirmed']=len(data.get('cleanup',[]))==8 and all(n.get('status')=='PASS' and n.get('owned_remaining')==0 for n in data['cleanup'])
 row['cases']=[]
 for name,case in data['cases'].items():
  if case['status'] not in ('PASS','FAIL','BLOCKED'):continue
  item={k:case.get(k) for k in ('status','reason','attempts','wall_seconds','last_execution','logs')}
  item.update(name=name,config=case.get('config'),metrics=case.get('metrics'))
  item['errors']=(case.get('errors') or [])[:6]
  row['cases'].append(item)
 row['result_directory']=str(path.parent)
 report['suites'].append(row)
print(json.dumps(report))
'''

def main(args):
    work=Path.cwd()/'short-window-case-report';transport=PodTransport(args,work)
    result=transport.call(0,REMOTE,30,'case-report')
    (work/'summary.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
    return 0 if result.get('transport_exit')==0 else 2

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))))
