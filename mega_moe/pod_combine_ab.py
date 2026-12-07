#!/usr/bin/env python3
"""使用既有绿色端凭据，在指定容器准备或分段执行固定版本 EP64 A/B。"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
import json
import logging
from pathlib import Path
import shlex
import sys

from pod_common import credentials, connect
from pod_ep64_status import probe


def compact_result(report):
    if report.get('action') != 'run':
        return report
    result = {key: report[key] for key in ('status', 'action', 'stop_reason', 'remaining_cases',
              'reason', 'error_type', 'npu_work_started') if key in report}
    result['results'] = []
    for group in report.get('completed', []):
        for row in group.get('results', [group]):
            result['results'].append({key: row[key] for key in (
                'variant', 'revision', 'bs', 'rank_max_mean_us', 'rank_max_span_mean_us',
                'verified_rank_profiles') if key in row})
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True, type=Path)
    options = json.loads(parser.parse_args().args_file.read_text())
    assert options['action'] in ('prepare', 'run')
    assert options['container'] == 'deepep_test'
    logging.disable(logging.CRITICAL)
    old = Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8'
    sys.path.insert(0, str(old / 'urma-bench/ssh-deps'))
    hosts, _, _ = credentials()
    assert hosts.index(options.pop('controller')) == 0
    # 预检已确认本任务控制机在既有清单中的索引为零。
    timeout = 1400 if options['action'] == 'prepare' else 1200
    source = Path(__file__).with_name('container_combine_ab.py').read_text()
    key = options['action'] + '-' + options['segment']
    assert key.replace('-', '').replace('_', '').isalnum() and len(key) < 70
    root = Path.cwd() / 'urma-bench/combine-ab' / key
    root.mkdir(parents=True, exist_ok=False)
    if options['action'] == 'run':
        with (root / 'preflight.log').open('w') as diagnostics, redirect_stdout(diagnostics):
            with ThreadPoolExecutor(max_workers=8) as pool:
                pods = list(pool.map(probe, range(8)))
        (root / 'occupancy.json').write_text(json.dumps(pods))
        counts = Counter(card for pod in pods for card in pod['cards'])
        if counts['idle'] != 64:
            report = {'status': 'NOT_RUN', 'reason': 'devices_not_all_idle',
                      'npu_work_started': False,
                      'occupancy': {name: counts[name] for name in ('idle', 'busy', 'unknown')}}
            (root / 'stdout.json').write_text(json.dumps(report))
            print(json.dumps(report), flush=True)
            return 0
    remote = '/tmp/mega-moe-e1cbe846-sync-ab/' + key
    with connect(0) as client:
        with client.open_sftp() as sftp:
            sftp.mkdir(remote)
            with sftp.file(remote + '/container.py', 'w') as stream:
                stream.write(source)
            with sftp.file(remote + '/options.json', 'w') as stream:
                stream.write(json.dumps(options))
        # 脚本与参数仅通过 stdin 交给容器，避免依赖宿主机与容器共享源码路径。
        dispatch = r'''import json,pathlib,subprocess,sys
root=pathlib.Path(sys.argv[1]); container=sys.argv[2]; limit=int(sys.argv[3])
source=(root/'container.py').read_text(); options=(root/'options.json').read_text()
with (root/'stdout.json').open('wb') as out,(root/'stderr.log').open('wb') as err:
 p=subprocess.run(['docker','exec',container,'/usr/bin/python3','-c',source,options],stdout=out,stderr=err,timeout=limit)
raw=(root/'stdout.json').read_bytes(); errors=(root/'stderr.log').read_bytes()
receipt={'container_exit_code':p.returncode,'stdout_bytes':len(raw),'stderr_bytes':len(errors)}
(root/'receipt.json').write_text(json.dumps(receipt))
if not raw or len(raw)>56000 or errors:
 print(json.dumps({'status':'FAIL','reason':'CONTAINER_OUTPUT_REQUIRES_READ_ONLY_RECOVERY',**receipt}))
 sys.exit(2)
try:
 report=json.loads(raw)
except ValueError:
 print(json.dumps({'status':'FAIL','reason':'INVALID_CONTAINER_JSON',**receipt}))
 sys.exit(2)
print(json.dumps(report)); sys.exit(p.returncode)
'''
        command = shlex.join(['python3', '-c', dispatch, remote, options['container'], str(timeout)])
        stdin, out, err = client.exec_command(command, timeout=timeout + 30)
        stdin.close()
        raw, errors = out.read(58001), err.read(4097)
        code = out.channel.recv_exit_status()
        (root / 'stdout.json').write_bytes(raw)
        (root / 'stderr.log').write_bytes(errors)
        assert len(raw) <= 58000 and not errors
        report = json.loads(raw)
        print(json.dumps(compact_result(report), allow_nan=False), flush=True)
        return code


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({'status': 'FAIL', 'error_type': type(exc).__name__,
                          'inspect_saved_segment_before_retry': True}))
        raise SystemExit(2)
