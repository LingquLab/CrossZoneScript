#!/usr/bin/env python3
"""短时只读监控 64 卡和部署运行锁；保留 SSH 连接，不启动测试或获取运行锁。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import shlex
import sys
import time

from pod_common import connect
from pod_ep64_status import REMOTE

LOCK_INNER = r'''import json,os,pathlib
p=pathlib.Path('/opt/deepgemm-ep64/etc/run.lock')
s=p.stat(); key=f'{os.major(s.st_dev):02x}:{os.minor(s.st_dev):02x}:{s.st_ino}'
count=sum(key in line.split() for line in pathlib.Path('/proc/locks').read_text().splitlines())
print(json.dumps({'key':key,'holders':count}))
'''

LOCK_OUTER = r'''import json,pathlib,subprocess,sys
try:
 p=subprocess.run(['docker','exec','deepep_test','/usr/bin/python3','-c',sys.argv[1]],capture_output=True,text=True,timeout=6)
 assert p.returncode==0 and not p.stderr
 report=json.loads(p.stdout); key=report['key']
 count=sum(key in line.split() for line in pathlib.Path('/proc/locks').read_text().splitlines())
 print(json.dumps({'state':'held' if count or report['holders'] else 'no_visible_holder'}))
except Exception:
 print(json.dumps({'state':'unknown'}))
'''


def emit(value):
    print(json.dumps(value, separators=(',', ':')), flush=True)


def attach(index):
    try:
        return connect(index)
    except Exception:
        return None


def cards(client):
    if client is None:
        return ['unknown'] * 8
    try:
        command = shlex.join(['timeout', '-k', '1', '20', 'python3', '-c', REMOTE])
        stdin, out, err = client.exec_command(command, timeout=23)
        stdin.close()
        raw, errors = out.read(4097), err.read(1025)
        if out.channel.recv_exit_status() or errors or len(raw) > 4096:
            return ['unknown'] * 8
        result = json.loads(raw)
        assert len(result) == 8 and all(x in ('idle', 'busy', 'unknown') for x in result)
        return result
    except Exception:
        return ['unknown'] * 8


def lock(client):
    if client is None:
        return 'unknown'
    try:
        command = shlex.join(['python3', '-c', LOCK_OUTER, LOCK_INNER])
        stdin, out, err = client.exec_command(command, timeout=10)
        stdin.close()
        raw, errors = out.read(1025), err.read(1025)
        assert out.channel.recv_exit_status() == 0 and not errors and len(raw) <= 1024
        state = json.loads(raw)['state']
        assert state in ('held', 'no_visible_holder', 'unknown')
        return state
    except Exception:
        return 'unknown'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True, type=Path)
    options = json.loads(parser.parse_args().args_file.read_text())
    assert options == {'seconds': 300, 'interval_seconds': 5, 'stable_idle_seconds': 15}
    logging.disable(logging.CRITICAL)
    old = Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8'
    sys.path.insert(0, str(old / 'urma-bench/ssh-deps'))
    root = Path.cwd() / 'urma-bench/combine-ab/monitor-1'
    root.mkdir(parents=True, exist_ok=False)
    clients = [None] * 8
    started = time.monotonic()
    deadline = started + options['seconds']
    history = []
    idle_since = None
    last_emit = started
    previous = None
    outcome = 'MONITOR_WINDOW_ENDED'
    try:
        with ThreadPoolExecutor(max_workers=9) as pool:
            clients = list(pool.map(attach, range(8)))
            next_connect = time.monotonic() + 30
            while time.monotonic() < deadline:
                tick = time.monotonic()
                if tick >= next_connect and deadline - tick > 75:
                    missing = [i for i, client in enumerate(clients)
                               if client is None or client.get_transport() is None or
                               not client.get_transport().is_active()]
                    for i in missing:
                        if clients[i] is not None:
                            clients[i].close()
                    for i, client in zip(missing, pool.map(attach, missing)):
                        clients[i] = client
                    next_connect = time.monotonic() + 30
                futures = [pool.submit(cards, client) for client in clients]
                lock_future = pool.submit(lock, clients[0])
                pods = [{'pod': i, 'cards': future.result()} for i, future in enumerate(futures)]
                run_lock = lock_future.result()
                counts = {state: sum(row['cards'].count(state) for row in pods)
                          for state in ('idle', 'busy', 'unknown')}
                now = time.monotonic()
                available = counts['idle'] == 64 and run_lock == 'no_visible_holder'
                idle_since = (idle_since if idle_since is not None else now) if available else None
                idle_for = now - idle_since if idle_since is not None else 0
                row = {'utc': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                       'elapsed_seconds': round(now - started, 1), 'counts': counts,
                       'run_lock': run_lock, 'observed_idle_seconds': round(idle_for, 1)}
                history.append({**row, 'pods': pods})
                with (root / 'samples.jsonl').open('a', encoding='utf-8') as stream:
                    stream.write(json.dumps(history[-1]) + '\n')
                identity = (tuple(counts.values()), run_lock)
                if identity != previous or now - last_emit >= 30:
                    emit({'monitor': row})
                    previous, last_emit = identity, now
                if available and idle_for >= options['stable_idle_seconds']:
                    outcome = 'OBSERVED_STABLE_IDLE'
                    break
                # 观察周期从本轮开始计时；单轮探测超时会使实际间隔超过五秒。
                remaining = min(deadline - time.monotonic(), options['interval_seconds'] - (time.monotonic() - tick))
                if remaining > 0:
                    time.sleep(remaining)
        report = {'read_only': True, 'npu_work_started': False, 'tests_launched': False,
                  'outcome': outcome, 'samples': len(history),
                  'elapsed_seconds': round(time.monotonic() - started, 1),
                  'last': history[-1] if history else None,
                  'lock_observation': '/proc/locks visibility only; no lock acquired or held',
                  'next_action': 'report availability; no automatic benchmark launch'}
        (root / 'summary.json').write_text(json.dumps(report, indent=2))
        emit(report)
    finally:
        for client in clients:
            if client is not None:
                client.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        emit({'status': 'FAIL', 'error_type': type(exc).__name__,
              'read_only': True, 'npu_work_started': False})
        raise SystemExit(2)
