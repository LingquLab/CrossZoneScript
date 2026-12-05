"""只读汇总固定 revision 的构建或预写测试回执，不重放任何任务。"""
import argparse
import json
from pathlib import Path
import re


def read(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    options = read(parser.parse_args().args_file)
    revision, task, iteration = (options[k] for k in ('revision', 'task', 'iteration'))
    assert re.fullmatch(r'[0-9a-f]{40}', revision)
    assert task in ('pod-tilexr-prebuilt-build', 'pod-tilexr-prebuilt-run', 'pod-tilexr-block-timing')
    assert isinstance(iteration, int) and iteration > 0
    label = {'pod-tilexr-prebuilt-build': 'pod-paced-build', 'pod-tilexr-prebuilt-run': 'pod-paced-prebuilt',
             'pod-tilexr-block-timing': 'pod-paced-blocks'}[task]
    root = Path.cwd() / 'urma-bench' / revision / label
    state = read(Path.cwd() / 'runs' / task / str(iteration) / 'execution/execution.json')
    state = state.get('execution', state)
    report = {'task': f'{task}/{iteration}', 'revision': revision,
              'execution': {k: state.get(k) for k in ('status', 'exit_code')},
              'failure': read(root / 'failure.json'), 'deployed': read(root / 'deploy.json'),
              'launched': (root / 'launch.json').exists(), 'node_exit_codes': read(root / 'node-exits.json')}
    execution_dir = Path.cwd() / 'runs' / task / str(iteration) / 'execution'
    connection_records = []
    execution_stages = []
    for path in (execution_dir / 'stdout.log', execution_dir.parent / 'stdout.log'):
        if not path.is_file():
            continue
        for line in path.read_text(encoding='utf-8', errors='replace').splitlines():
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if 'ssh_auth' in record:
                auth = record['ssh_auth']
                connection_records.append({key: auth[key] for key in
                    ('host_index', 'status', 'error_type', 'reason') if key in auth})
            elif 'stage' in record:
                execution_stages.append({key: record[key] for key in
                    ('stage', 'revision', 'exit', 'stderr_bytes', 'error_type') if key in record})
            elif 'connect_failures' in record:
                report['connect_failures'] = record['connect_failures']
    report['connection_records'] = connection_records[-24:]
    report['execution_stages'] = execution_stages[-8:]
    build_root = root.with_name('pod-paced-build')
    report['build_delivery_failure'] = read(build_root / 'delivery-failure.json')
    report['source_prepared'] = (build_root / 'source-manifest.json').exists()
    git_log = build_root / 'delivery-git.log'
    if git_log.is_file():
        text = git_log.read_text(encoding='utf-8', errors='replace').lower()
        report['git_failure_signals'] = [key for key in (
            'could not resolve host', 'unable to access', 'connection was reset', 'failed to connect',
            'connection timed out', 'ssl certificate problem', 'not a git repository', 'could not read username',
            'authentication failed', 'requested url returned error', 'remote branch', 'repository not found') if key in text]
    report['build'] = read(build_root / 'host0-build.stdout.json')
    if label != 'pod-paced-build':
        report['summary'] = read(root / 'verified-summary.json')
        failures = []
        for node in range(8):
            for rank in range(node * 8, node * 8 + 8):
                path = root / f'node{node}/rank{rank}.log'
                if path.exists():
                    text = path.read_text(errors='replace')
                    lines = [line[:350] for line in text.splitlines() if re.match(r'^FAIL|^ERROR', line)]
                    if lines: failures.append({'rank': rank, 'errors': lines[:2]})
        report['rank_failures'] = failures[:8]
    print(json.dumps(report, allow_nan=False), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
