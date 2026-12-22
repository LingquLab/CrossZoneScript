import datetime
import json
import pathlib
import shlex
import subprocess
import sys

from peer_eighteen_each32_wqe8_across_run import SCRIPT, STAGE


def main():
    state = json.loads((STAGE / 'peer-eighteen-deploy-state.json').read_text())
    assert state['revision'] == '4f90674f6202d1b1381bbba3c106c8ec950cc588'
    remote = state['remote']
    source = STAGE / 'peer_eighteen_each32_wqe8_across_run.py'
    source.write_bytes(SCRIPT.encode())
    upload = subprocess.run(['scp', '-q', '-o', 'BatchMode=yes', source.name,
                             'root@90.90.93.79:' + remote + '/'], cwd=STAGE,
                            capture_output=True, text=True, timeout=30)
    assert upload.returncode == 0, upload.stderr[-1000:]
    # 从逐档落盘记录恢复，连接中断后不会重复已经通过的配置。
    query = ("import pathlib,json; root=pathlib.Path(" + repr(remote + '/eighteen-jetty-each32-wqe8-across-matrix') +
             "); values=[json.loads(p.read_text()) for p in root.rglob('result.json')]; "
             "assert all(v['revision']=='4f90674f6202d1b1381bbba3c106c8ec950cc588' and v['payload_verified'] and v['worker_exit_checked'] for v in values); "
             "assert len(values)==len({(v['path'],v['tokens_per_wqe'],v['tokens_per_peer']) for v in values}); print(len(values))")
    initial = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                              'root@90.90.93.79', 'python3 -c ' + shlex.quote(query)],
                             capture_output=True, text=True, timeout=30)
    assert initial.returncode == 0, initial.stderr[-1000:]
    completed = int(initial.stdout.strip())
    assert 0 <= completed <= 1
    print(json.dumps({'starting_verified_cases': completed}), flush=True)
    # 每个 SSH 会话只运行一档，前台 shell 保留 Python 主控的真实退出状态。
    for step in range(1 - completed):
        stamp = datetime.datetime.now().strftime('%Y%m%dT%H%M%S')
        debug = STAGE / ('ssh-peer-eighteen-each32-wqe8-across-' + stamp + '-' + str(step) + '.log')
        supervisor = ('python3 -u ' + shlex.quote(remote + '/peer_eighteen_each32_wqe8_across_run.py') +
                      '; task_exit=$?; echo REMOTE_RUNNER_EXIT=$task_exit; exit $task_exit')
        command = ['ssh', '-vv', '-E', str(debug), '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                   '-o', 'ServerAliveInterval=5', '-o', 'ServerAliveCountMax=6',
                   'root@90.90.93.79', 'bash -c ' + shlex.quote(supervisor)]
        result = subprocess.run(command, capture_output=True, text=True, timeout=330)
        (STAGE / ('peer-eighteen-each32-wqe8-across-case-' + stamp + '-' + str(step) + '.log')).write_text(
            result.stdout + result.stderr, encoding='utf-8')
        progress = None
        for line in result.stdout.splitlines():
            if line.startswith('REMOTE_RUNNER_EXIT='):
                print(line, flush=True)
                continue
            try:
                value = json.loads(line)
            except ValueError:
                continue
            if isinstance(value, dict) and value.get('heartbeat'):
                continue
            if isinstance(value, dict) and 'system_send_GBps' in value:
                value = {k: v for k, v in value.items() if k not in ('per_rank', 'directory')}
            if isinstance(value, dict) and 'passed_cases' in value:
                progress = value
            print(json.dumps(value), flush=True)
        text = debug.read_text(encoding='utf-8', errors='replace') if debug.is_file() else ''
        selected = [v[:650] for v in text.splitlines() if any(k in v.lower() for k in
                    ['exit status', 'exit-signal', 'received disconnect', 'connection closed',
                     'connection reset', 'killed by signal', 'fatal', 'timed out', 'disconnected'])][-8:]
        print(json.dumps({'sequence': step + 1, 'ssh_exit': result.returncode,
                          'ssh_status': selected}), flush=True)
        if result.returncode:
            sys.stderr.write((result.stderr + chr(10) + chr(10).join(selected))[-2300:])
            raise SystemExit(result.returncode)
        assert progress and progress['cases_completed_this_execution'] == 1
        assert progress['passed_cases'] == completed + 1, 'Unexpected cumulative validation count'
        completed += 1
    assert completed == 1
    print(json.dumps({'requested_case_passed': True, 'revision': state['revision'],
                      'matrix': remote + '/eighteen-jetty-each32-wqe8-across-matrix'}), flush=True)


if __name__ == '__main__':
    main()
