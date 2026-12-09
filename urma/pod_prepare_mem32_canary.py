"""在独立测试目录构建MEM32单例候选；只做CPU工作，不启动全量扫描。"""
import argparse
import hashlib
import json
from pathlib import Path

from pod_transport import PodTransport

CASE = 'groups64-dispatch-row10240-mesh_all_mem-clos_fullmesh-bs256-write-single-k1-db8-qp16_8-expert_peer-direct-sq0'


def single_case_controller(text):
    changes = {
        "expected=312 if suite=='dispatch' else 8":
            "matrix_expected=312 if suite=='dispatch' else 8\n    expected=len(args['selected_case_names'])\n    assert expected==1 and suite=='dispatch','CANARY_MUST_SELECT_ONE_DISPATCH_CASE'",
        "excluded=[n for n,c in report['cases'].items() if c['phase']==first['phase'] and n not in names]":
            "excluded=[n for n in plan['phases'][first['phase']]['specs'] if n not in names]",
        "r.get('nightly_cases')==expected": "r.get('nightly_cases')==matrix_expected",
        "for name in names:\n                    assert name not in report['cases']":
            "for name in names:\n                    if name not in args['selected_case_names']:continue\n                    assert name not in report['cases']",
    }
    for old,new in changes.items():
        assert text.count(old)==1, 'CONTROLLER_LAYOUT_CHANGED'
        text=text.replace(old,new)
    compile(text,'mem32-single-case-controller','exec')
    return text


def main(args):
    work=Path.cwd()/'mem32-canary-prepare';work.mkdir(exist_ok=True)
    transport=PodTransport(args,work)
    if args.get('inspect'):
        query='''import json,pathlib
root=pathlib.Path('/opt/tilexr-comm-nightly-86d5/mem32-canary')
report={'npu_test_run':False,'scope':'saved canary evidence only'}
for name in ('prepare.json','canary-run.json'):
 p=root/name
 if p.is_file():report[name]=json.loads(p.read_text())
for name in ('logs/build.log','logs/canary.log'):
 p=root/name
 if p.is_file():report[name]=[s[:260] for s in p.read_text(errors='replace').splitlines() if any(v in s for v in ('error:','Error','Traceback','AssertionError'))][-10:]
if (root/'canary-run.json').is_file():
 run=json.loads((root/'canary-run.json').read_text())['run_id']
 p=root/'state'/('dispatch-nightly-'+run)/'summary.json'
 if p.is_file():
  data=json.loads(p.read_text());report['progress']={k:data.get(k) for k in ('status','reason','cases_passed','cases_failed','cases_pending','npu_may_be_active','cleanup')}
  report['last_nodes']=[{k:n.get(k) for k in ('node','status','reason','errors','current_case','occupancy_at_stop')} for n in data.get('attempts',[{}])[-1].get('nodes',[])]
print(json.dumps(report))
'''
        row=transport.call(0,query,45,'mem32-read-evidence')
        # 完整SDK哈希留在绿区，回传只包含单例相关证据。
        if 'prepare.json' in row:
            row['prepare.json'].pop('sdk_artifacts',None)
            row['prepare.json'].pop('isolated_nodes',None)
            row['prepare.json'].pop('nodes',None)
        print(json.dumps(row));return 0
    names=('mem32_overlay.py','pod_transport.py','native_ssh_probe.py','pod_ssh_auth.py',
           'nightly_records.py','remote_dispatch_control.py','pod_run_grouped_nightly.py')
    files={name:Path(__file__).with_name(name).read_text() for name in names}
    files['pod_run_grouped_nightly.py']=single_case_controller(files['pod_run_grouped_nightly.py'])
    fields=dict(previous_deployment_id='56a19fce20ed877a8a634622a8aa596dd656e6f389404e34c77bee0f3a6a919c',
                selected_cases=[CASE],files=files,resume_after_line_endings=args.get('resume_after_line_endings',False))
    body=Path(__file__).with_name('mem32_prepare_remote.py').read_text()
    row=transport.call(0,'CONFIG='+repr(fields)+'\n'+body,800,'mem32-prepare')
    (work/'summary.json').write_text(json.dumps(row,indent=2))
    if row.get('status')=='CANARY_PREPARED_PAUSED' and args.get('run_canary') is True:
        body=Path(__file__).with_name('mem32_run_remote.py').read_text()
        row=transport.call(0,body,620,'mem32-single-case')
        (work/'canary-run.json').write_text(json.dumps(row,indent=2))
        print(json.dumps(row))
        return 0 if row.get('status')=='PASS' and row.get('cases_passed')==1 and row.get('cleanup_confirmed') else 2
    print(json.dumps(row))
    return 0 if row.get('status')=='CANARY_PREPARED_PAUSED' and row.get('transport_exit')==0 else 2


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))))
