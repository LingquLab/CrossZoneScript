"""读取已退出监控的准备阶段证据和主机 RootInfo 条件，不重放构建或 NPU 测试。"""
import argparse
import concurrent.futures
import json
from pathlib import Path
from pod_transport import PodTransport


def main(args):
    root = Path.cwd()
    report = {'scope': 'saved preparation evidence and read-only host prerequisites; no build or NPU initialization'}
    locations = {
        'watch': root / ('dispatch-watch-' + args['run_id']) / 'summary.json',
        'prepare': root / ('tilexr-basic-prepare-' + args['revision'][:12]) / 'summary.json',
        'stage': root / ('basic-cluster-stage-' + args['revision'][:12]) / 'summary.json',
    }
    for name, path in locations.items():
        if not path.is_file():
            report[name] = {'saved': False}
            continue
        data = json.loads(path.read_text())
        row = {key: data[key] for key in ['status', 'reason', 'failure_stage', 'error_type', 'npu_test_run', 'cases_passed', 'cases_failed'] if key in data}
        for field in ['cleanup', 'preparation']:
            if field in data:
                row[field] = [{key: n[key] for key in ['node', 'status', 'reason', 'error_type', 'owned_remaining'] if key in n} for n in data[field]]
        if 'remote' in data:
            remote = data['remote'].get('result', data['remote'])
            row['remote'] = {key: remote[key] for key in ['status', 'active_stage', 'failure_stage', 'error_type', 'steps'] if key in remote}
        report[name] = row
    log = root / ('tilexr-basic-prepare-' + args['revision'][:12]) / 'git.log'
    if log.is_file():
        text = log.read_bytes()[-65536:].decode('utf-8', 'replace').lower()
        report['git_error_categories'] = [key for key, token in {
            'CERTIFICATE': 'certificate', 'RESOLVE_HOST': 'could not resolve host',
            'AUTHENTICATION': 'authentication failed', 'GIT_NOT_FOUND_REF': 'not our ref',
            'FILENAME_TOO_LONG': 'filename too long', 'CONNECTION_RESET': 'connection was reset',
            'CONNECTION_TIMEOUT': 'timed out', 'PROXY': 'proxy', 'GIT_OBJECT_MISSING': 'bad object',
        }.items() if token in text]
    transport = PodTransport(args, root / 'pod-host-prerequisites')
    source = """import json,pathlib,shutil,sys
print(json.dumps({'status':'OBSERVED','rootinfo_present':pathlib.Path('/etc/hccl_rootinfo.json').is_file(),
'generator_present':shutil.which('mindcluster-tools') is not None,
'rootinfo_candidates':[p.name for p in pathlib.Path('/etc').glob('hccl_rootinfo.json*') if p.is_file()],
'python_version':sys.version.split()[0]}))
"""
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        report['hosts'] = list(pool.map(lambda node: transport.call(node, source, 30, 'prerequisites'), range(8)))
    print(json.dumps(report))
    return 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    raise SystemExit(main(json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))))
