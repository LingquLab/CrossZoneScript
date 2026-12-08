"""依据已保存的成功验收记录更新交接说明；不构建、不启动测试。"""
import argparse
import concurrent.futures
import hashlib
import json
from pathlib import Path

from pod_transport import PodTransport


REMOTE = '''import hashlib,json,pathlib
root=pathlib.Path(ROOT)
assert (root/'NODE.json').is_file()
assert json.loads((root/'NODE.json').read_text())['node']==NODE
if NODE==0:
 assert json.loads((root/'DEPLOYMENT.json').read_text())['deployment_id']==RECEIPT['deployment_id']
 assert not (root/'state/nightly-suite.active.json').exists(),'ACTIVE_TASK'
 assert not (root/'NEEDS_SYNC.json').exists(),'INCOMPLETE_DEPLOYMENT'
path=root/'HANDOFF.md'
assert hashlib.sha256(path.read_bytes()).hexdigest() in ALLOWED_HASHES,'HANDOFF_MODIFIED_SINCE_INSTALL'
for name,body in [('HANDOFF.md',DOCUMENT),('HANDOFF_ACCEPTANCE.json',json.dumps(RECEIPT,indent=2))]:
 path=root/name;temp=path.with_suffix('.tmp');temp.write_text(body);temp.replace(path)
print(json.dumps({'node':NODE,'status':'PASS','deployment_id':RECEIPT['deployment_id'],'npu_test_run':False}))
'''


def main(args):
    work=Path.cwd()/'cluster-handoff-install'
    saved=json.loads((work/'summary.json').read_text())
    verification=saved['verification']
    assert saved['status']=='DEPLOYED_PAUSED' and verification['status']=='PASS'
    assert verification['check']['status']=='PASS' and not saved['npu_test_run']
    assert verification['progress']['cases_pending']==320 and not verification['progress']['npu_test_run']
    assert len(saved['nodes'])==8 and all(n['status']=='PASS' for n in saved['nodes'])
    document=Path(__file__).with_name('HANDOFF.md').read_text()
    receipt=dict(status='DEPLOYED_PAUSED',deployment_id=verification['deployment_id'],
                 expected_cases=320,cases_pending_at_acceptance=320,npu_test_run=False,
                 offline_steps=verification['offline_steps'],check=verification['check'],
                 execution=dict(task_id='pod94-install-machine-handoff',iteration=1,
                                controller_revision='b4c9e509dd8fffabd31910cda76af398f8c2c954'))
    hashes=[args['previous_document_sha256'],hashlib.sha256(document.encode()).hexdigest()]
    transport=PodTransport(args,work)
    def write(node):
        fields=dict(ROOT=saved['root'],NODE=node,RECEIPT=receipt,DOCUMENT=document,ALLOWED_HASHES=hashes)
        return transport.call(node,'\n'.join(k+'='+repr(v) for k,v in fields.items())+'\n'+REMOTE,30,'finalize-document')
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        nodes=list(pool.map(write,range(8)))
    report=dict(status='PASS' if all(n.get('status')=='PASS' and n.get('transport_exit')==0 for n in nodes) else 'FAIL',
                nodes=nodes,npu_test_run=False)
    (work/'documentation.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report))
    return 0 if report['status']=='PASS' else 2


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))))
