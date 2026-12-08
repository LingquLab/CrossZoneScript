"""固定 burst-ready 分支的独立构建、八节点分发与CPU核验；不启动NPU。"""
import concurrent.futures
import contextlib
import hashlib
import json
from pathlib import Path

import pod_prepare_dispatch
import pod_stage_basic
from pod_transport import PodTransport
from burst_matrix import REVISION, cases


def main(args):
    revision=args['revision'];assert revision==REVISION,'UNEXPECTED_BURST_REVISION'
    work=Path.cwd()/('burst-nightly-ready-'+revision[:12]);work.mkdir(exist_ok=True)
    report=dict(revision=revision,status='FAIL',npu_test_run=False,npu_initialized=False,expected_cases=8,nodes=[])
    try:
        common={key:args[key] for key in ('revision','host','credential_file')};common['root_prefix']=args.get('root_prefix');common['full_source']=args.get('full_source',False);common['suite']='burst';common['runtime']=args.get('runtime','container')
        build=Path.cwd()/('tilexr-basic-prepare-'+revision[:12])/'summary.json'
        if not (args.get('reuse_build') or args.get('reuse_staged')):
            with (work/'build.log').open('w') as log,contextlib.redirect_stdout(log):
                assert pod_prepare_dispatch.main(dict(common,container='deepep_test_zzy',sdk_revision=args['sdk_revision']))==0,'BURST_BUILD_FAILED'
        built=json.loads(build.read_text());assert built.get('runtime','container')==common['runtime']
        assert built['status']=='PASS' and built['revision']==revision
        if not args.get('reuse_staged'):
            with (work/'stage.log').open('w') as log,contextlib.redirect_stdout(log):
                assert pod_stage_basic.main(dict(common,resume_failed=args.get('resume_failed',False)))==0,'BURST_STAGE_FAILED'
        stage=json.loads((Path.cwd()/('basic-cluster-stage-'+revision[:12])/'summary.json').read_text())
        assert stage.get('runtime','container')==common['runtime']
        assert stage['status']=='PASS' and len(stage['nodes'])==8
        artifacts=stage['nodes'][0]['artifacts'];assert all(row['status']=='PASS' and row['artifacts']==artifacts for row in stage['nodes'])
        adapter=Path(__file__).with_name('burst_matrix.py').read_text();sha=hashlib.sha256(adapter.encode()).hexdigest()
        transport=PodTransport(args,work);control=Path(__file__).with_name('remote_dispatch_control.py').read_text()
        run_id='burst-preflight-'+revision[:12]
        def prepare(node):
            destination=((common['root_prefix'] or '/tmp/tilexr-native-86d5-') if common['runtime']=='host' else '/workspace/tilexr-dispatch-86d5-')+revision[:12]+'/burst_matrix.py'
            delivery='import json,subprocess,hashlib\n'
            delivery+='content='+repr(adapter)+'\nassert hashlib.sha256(content.encode()).hexdigest()=='+repr(sha)+'\n'
            if common['runtime']=='host':
                delivery+='from pathlib import Path\nPath('+repr(destination)+').write_text(content)\n'
            else:
                delivery+='p=subprocess.run(["docker","exec","-i","deepep_test_zzy","python3","-c",'+repr('from pathlib import Path;import sys;Path('+repr(destination)+').write_text(sys.stdin.read())')+'],input=content,text=True,capture_output=True,timeout=15)\nassert p.returncode==0\n'
            delivery+='print(json.dumps({"status":"PASS","sha256":hashlib.sha256(content.encode()).hexdigest()}))'
            row=transport.call(node,delivery,45,'adapter-delivery');assert row.get('status')=='PASS' and row.get('sha256')==sha,'BURST_ADAPTER_DELIVERY_FAILED'
            config=dict(root_prefix=common['root_prefix'],runtime=common['runtime'],suite='burst',revision=revision,run_id=run_id,node=node,action='nightly_prepare',seed=transport.hosts[0],artifacts=artifacts,adapter_sha256=sha)
            return transport.call(node,'CONFIG='+repr(config)+'\n'+control,150,'burst-preflight')
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:report['nodes']=list(pool.map(prepare,range(8)))
        assert all(row.get('revision')==revision and row.get('run_id')==run_id and row.get('status')=='PASS' and row.get('nightly_cases')==8 for row in report['nodes']),'BURST_PREFLIGHT_FAILED'
        report.update(runtime=common['runtime'],status='PREPARED_PAUSED',artifacts=artifacts,adapter_sha256=sha,rounds={'warmup':10,'samples':10},cases=cases())
    except Exception as exc:
        report.update(error_type=type(exc).__name__,reason=str(exc)[:120] if isinstance(exc,AssertionError) else None)
    (work/'summary.json').write_text(json.dumps(report,indent=2))
    print(json.dumps({k:v for k,v in report.items() if k not in ('cases','nodes')}|{'nodes':[{k:row.get(k) for k in ('node','status','nightly_cases','reason')} for row in report['nodes']]}))
    return 0 if report['status']=='PREPARED_PAUSED' else 2
