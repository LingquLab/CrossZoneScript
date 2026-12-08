"""复核已构建的八节点产物并保存启动包；不查询占用、不初始化 NPU、不启动监控。"""
import argparse
import concurrent.futures
import hashlib
import json
from pathlib import Path
import re
import shutil
import time

from pod_transport import PodTransport


def main(args):
    revision = args['revision']
    assert re.fullmatch('[0-9a-f]{40}', revision)
    controller = args['controller_revision']
    assert re.fullmatch('[0-9a-f]{40}', controller)
    work = Path.cwd() / ('dispatch-ready-' + revision[:12])
    work.mkdir(exist_ok=True)
    report = dict(revision=revision, controller_revision=controller, status='FAIL',
                  npu_test_run=False, npu_initialized=False, monitor_started=False,
                  automatic_launch_enabled=False, nodes=[])
    try:
        stage = json.loads((Path.cwd() / ('basic-cluster-stage-' + revision[:12]) / 'summary.json').read_text())
        assert stage['status'] == 'PASS' and stage['revision'] == revision
        assert len(stage['nodes']) == 8
        artifacts = stage['nodes'][0]['artifacts']
        assert all(row['status'] == 'PASS' and row['artifacts'] == artifacts for row in stage['nodes'])
        transport = PodTransport(args, work)
        body = Path(__file__).with_name('remote_dispatch_control.py').read_text()
        run_id = 'pod94-preflight-' + revision[:12]
        def call(node, action):
            cfg = dict(revision=revision, run_id=run_id, node=node, action=action, artifacts=artifacts, seed=transport.hosts[0])
            row = transport.call(node, 'CONFIG=' + repr(cfg) + '\n' + body, 150, action)
            if row.get('revision') != revision or row.get('run_id') != run_id:
                return dict(node=node, status='UNKNOWN', reason=row.get('reason', 'IDENTITY_NOT_VERIFIED'))
            return row
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            report['nodes'] = list(pool.map(lambda node: call(node, 'prepare'), range(8)))
        assert all(row.get('status') == 'PASS' and row.get('base_cases') == 72 for row in report['nodes'])
        plan = call(0, 'plan')
        assert plan.get('status') == 'PASS'
        groups = plan['groups']
        assert {q: len(names) for q, names in groups.items()} == {'8:8':36, '16:8':36}
        assert len(set().union(*(set(names) for names in groups.values()))) == 72
        (work / 'cases.json').write_text(json.dumps(groups, indent=2))
        runner = work / 'runner'
        runner.mkdir(exist_ok=True)
        names = ('pod_watch_dispatch.py', 'pod_transport.py', 'native_ssh_probe.py',
                 'pod_prepare_dispatch.py', 'remote_prepare_dispatch.py',
                 'pod_stage_basic.py', 'remote_stage_basic.py', 'remote_dispatch_control.py')
        hashes = {}
        for name in names:
            content = Path(__file__).with_name(name).read_bytes()
            compile(content, name, 'exec')
            shutil.copyfile(Path(__file__).with_name(name), runner / name)
            hashes[name] = hashlib.sha256(content).hexdigest()
        settings = {key: args[key] for key in ('revision', 'host', 'credential_file')}
        settings.update(run_id='pod94-basic72-' + time.strftime('%Y%m%dT%H%M%SZ', time.gmtime()),
                        reuse_staged=True, monitor_seconds=28800, window_seconds=180)
        (work / 'start-args.json').write_text(json.dumps(settings, indent=2))
        starter = '''import argparse,hashlib,json,pathlib,subprocess,sys
p=argparse.ArgumentParser();p.add_argument('--start',action='store_true');args=p.parse_args()
root=pathlib.Path(__file__).resolve().parent
state=json.loads((root/'summary.json').read_text())
assert state['status']=='PREPARED_PAUSED'
for name,sha in state['runner_sha256'].items():
 assert hashlib.sha256((root/'runner'/name).read_bytes()).hexdigest()==sha
if not args.start:
 print('PREPARED_PAUSED: no monitor or NPU test started');raise SystemExit(0)
raise SystemExit(subprocess.call([sys.executable,str(root/'runner/pod_watch_dispatch.py'),'--args-file',str(root/'start-args.json')],cwd=root.parent))
'''
        compile(starter, 'start-prepared.py', 'exec')
        (work / 'start-prepared.py').write_text(starter)
        report.update(status='PREPARED_PAUSED', expected_cases=72, rounds={'warmup':5,'samples':5},
                      poll_seconds=5, required_idle_checks=2, window_seconds=180, cooldown_seconds=60,
                      artifacts=artifacts, runner_sha256=hashes, starter=str(work / 'start-prepared.py'),
                      candidate_root='/workspace/tilexr-dispatch-86d5-' + revision[:12])
    except Exception as exc:
        report['error_type'] = type(exc).__name__
    (work / 'summary.json').write_text(json.dumps(report, indent=2))
    summary = {key:value for key,value in report.items() if key not in ('runner_sha256', 'nodes')}
    summary['nodes'] = [{'node':row['node'], 'status':row.get('status'), 'base_cases':row.get('base_cases'),
                         'reason':row.get('reason'), 'error_type':row.get('error_type')} for row in report['nodes']]
    print(json.dumps(summary))
    return 0 if report['status'] == 'PREPARED_PAUSED' else 2


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    raise SystemExit(main(json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))))
