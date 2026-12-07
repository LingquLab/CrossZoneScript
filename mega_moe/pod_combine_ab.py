#!/usr/bin/env python3
"""使用既有绿色端凭据，在指定容器准备或分段执行固定版本 EP64 A/B。"""
import argparse
import json
import logging
from pathlib import Path
import shlex
import sys
import time

from pod_common import credentials
from pod_ep64_mte_read import connect_hosts


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True, type=Path)
    options = json.loads(parser.parse_args().args_file.read_text())
    assert options['action'] in ('prepare', 'run', 'prepare_run', 'collect_saved')
    assert options['container'] == 'deepep_test'
    study = options.get('study', 'data-as-flag')
    assert study in ('data-as-flag', 'sentinel', 'sentinel-collective', 'sentinel-deadline', 'sync-upper-bound')
    wait_seconds = options.get('resource_wait_seconds', 300)
    assert wait_seconds in (300, 1800)
    predecessor = options.pop('after_task', None)
    if predecessor is not None:
        assert predecessor == {'task': 'pod-sentinel-candidate', 'iteration': 2}
        receipt = Path.cwd() / 'runs/pod-sentinel-candidate/2/execution/execution.json'
        deadline = time.monotonic() + 600
        while True:
            assert receipt.is_file(), 'PREDECESSOR_RECEIPT_NOT_FOUND'
            state = json.loads(receipt.read_text())
            state = state.get('execution', state)
            if state.get('status') != 'RUNNING':
                assert state.get('status') == 'EXITED', 'PREDECESSOR_NEEDS_RECOVERY'
                break
            assert time.monotonic() < deadline, 'PREDECESSOR_STILL_RUNNING'
            time.sleep(5)
    logging.disable(logging.CRITICAL)
    old = Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8'
    sys.path.insert(0, str(old / 'urma-bench/ssh-deps'))
    hosts, _, _ = credentials()
    assert hosts.index(options.pop('controller')) == 0
    # 预检已确认本任务控制机在既有清单中的索引为零。
    timeout = 1400 if options['action'] == 'prepare' else wait_seconds + 900
    if options['action'] == 'prepare_run':
        timeout += 1200
    source = Path(__file__).with_name('container_combine_ab.py').read_text()
    key = options['action'] + '-' + options['segment']
    assert key.replace('-', '').replace('_', '').isalnum() and len(key) < 70
    namespace = {'data-as-flag': 'combine-ab', 'sentinel': 'combine-sentinel',
                 'sentinel-collective': 'sentinel-collective',
                 'sentinel-deadline': 'sentinel-deadline',
                 'sync-upper-bound': 'sync-upper-bound'}[study]
    root = Path.cwd() / 'urma-bench' / namespace / key
    root.mkdir(parents=True, exist_ok=False)
    remote_parent = '/tmp/mega-moe-ceab9981-' + namespace
    remote = remote_parent + '/' + key
    with connect_hosts({}, (0,))[0] as client:
        client.get_transport().set_keepalive(15)
        with client.open_sftp() as sftp:
            try:
                sftp.stat(remote_parent)
            except FileNotFoundError:
                sftp.mkdir(remote_parent)
            try:
                sftp.mkdir(remote)
            except OSError:
                raise RuntimeError('REMOTE_SEGMENT_ALREADY_EXISTS_INSPECT_FIRST') from None
            with sftp.file(remote + '/container.py', 'w') as stream:
                stream.write(source)
            with sftp.file(remote + '/options.json', 'w') as stream:
                stream.write(json.dumps(options))
        # 脚本与参数仅通过 stdin 交给容器，避免依赖宿主机与容器共享源码路径。
        dispatch = r'''import json,os,pathlib,subprocess,sys
root=pathlib.Path(sys.argv[1]); container=sys.argv[2]; limit=int(sys.argv[3])
source=(root/'container.py').read_text(); options=(root/'options.json').read_text()
import time
with (root/'stdout.json').open('wb') as out,(root/'stderr.log').open('wb') as err:
 p=subprocess.Popen(['docker','exec','-i',container,'/usr/bin/python3','-c',source,options],stdout=out,stderr=err)
 started=time.monotonic()
 (root/'execution.json').write_text(json.dumps({'status':'RUNNING','supervisor_pid':os.getpid(),'pid':p.pid,'started':time.time()}))
 while p.poll() is None:
  print(json.dumps({'heartbeat':True,'elapsed_seconds':round(time.monotonic()-started)}),flush=True)
  try:p.wait(timeout=min(10,max(1,limit-(time.monotonic()-started))))
  except subprocess.TimeoutExpired:
   if time.monotonic()-started>=limit:
    p.terminate();p.wait(timeout=45)
    raise RuntimeError('CONTAINER_EXECUTION_TIMEOUT')
 (root/'execution.json').write_text(json.dumps({'status':'EXITED','supervisor_pid':os.getpid(),'pid':p.pid,'exit_code':p.returncode,'wall_seconds':time.monotonic()-started}))
raw=(root/'stdout.json').read_bytes(); errors=(root/'stderr.log').read_bytes()
assert len(raw)<=56000 and not errors, 'CONTAINER_OUTPUT_REQUIRES_READ_ONLY_RECOVERY'
report=json.loads(raw); print(json.dumps(report)); sys.exit(p.returncode)
'''
        command = shlex.join(['python3', '-c', dispatch, remote, options['container'], str(timeout)])
        stdin, out, err = client.exec_command(command, timeout=timeout + 30)
        stdin.close()
        raw, errors = out.read(58001), err.read(4097)
        code = out.channel.recv_exit_status()
        (root / 'ssh-execution.json').write_text(json.dumps({'exit_code': code, 'stdout_bytes': len(raw),
                                                            'stderr_bytes': len(errors)}))
        (root / 'stdout.json').write_bytes(raw)
        (root / 'stderr.log').write_bytes(errors)
        assert len(raw) <= 58000 and not errors
        reports = [json.loads(line) for line in raw.decode().splitlines()]
        if not reports or reports[-1].get('heartbeat'):
            raise RuntimeError(f'REMOTE_RESULT_MISSING_SSH_EXIT:{code}')
        report = reports[-1]
        # 完整结果已落盘，回传表格和状态，避免大段日志再次阻塞 outbox。
        compact = {key: report[key] for key in (
            'status', 'action', 'stop_reason', 'remaining_cases', 'wall_seconds',
            'results_root', 'error_type', 'reason', 'retained_logs', 'active_case',
            'revisions') if key in report}
        compact['study'] = study
        compact['precision_checked'] = False
        if 'completed' in report:
            compact['columns'] = ['variant', 'bs', 'timer', 'p50_us', 'p95_us', 'p99_us']
            if study == 'sync-upper-bound':
                compact['base_meaning'] = 'matched cleanup control derived from c69b0dae'
                compact['columns'] += ['rank_max_mean_us', 'rank_max_span_mean_us', 'rank_max_cleanup_mean_us']
            compact['rows'] = [[row.get(key) for key in compact['columns']] for row in report['completed']]
            compact['verified_rank_profiles'] = [row['verified_rank_profiles'] for row in report['completed']]
        builds = report.get('builds', report.get('preparation', {}).get('builds', []))
        if builds:
            compact['builds'] = [{'variant': row['variant'], 'revision': row['revision'],
                                  'status': row['status']} for row in builds]
        text = json.dumps(compact, allow_nan=False, separators=(',', ':'))
        assert len(text.encode()) < 1800, 'SHORT_SUMMARY_REQUIRED'
        print(text, flush=True)
        return code


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({'status': 'FAIL', 'error_type': type(exc).__name__,
                          'transport_reason': str(exc) if str(exc).startswith('REMOTE_RESULT_MISSING_SSH_EXIT:') else None,
                          'inspect_saved_segment_before_retry': True}))
        raise SystemExit(2)
