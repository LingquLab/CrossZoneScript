"""停止本会话负责的 URMA 测试启动器及 rank，复查残留。"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import logging
from pathlib import Path
import sys

import grouped_write_expanded as expanded
from deploy import password, remote_run
import selected_matrix as runner


STOP = r'''
import json
import os
from pathlib import Path
import signal
import sys
import time

root = sys.argv[1]
jobs = {root, root + '-expanded', root + '-expanded-5round'}
me = os.getpid()
uid = os.getuid()
ancestors = {me}
parent = os.getppid()
while parent > 1 and parent not in ancestors:
    ancestors.add(parent)
    try:
        parent = int((Path('/proc') / str(parent) / 'stat').read_text().rsplit(')', 1)[1].split()[1])
    except OSError:
        break

def belongs(value):
    return any(value == job or value.startswith(job + '/') for job in jobs)

def inspect():
    owned, others = {}, 0
    for proc in Path('/proc').iterdir():
        if not proc.name.isdigit() or int(proc.name) in ancestors:
            continue
        try:
            stat = (proc / 'stat').read_text().rsplit(')', 1)[1].split()
            if stat[0] == 'Z':
                continue
            argv = (proc / 'cmdline').read_bytes().decode(errors='replace').strip('\0').split('\0')
            exe = os.readlink(proc / 'exe')
            cwd = os.readlink(proc / 'cwd')
            if proc.stat().st_uid != uid:
                continue
        except OSError:
            continue
        name = Path(exe).name
        bench = name in ('urma_bench', 'urma-bench')
        launcher = name in ('bash', 'timeout', 'flock') and any(belongs(arg) for arg in argv[1:])
        launcher |= name.startswith('python') and belongs(cwd)
        if (bench and (belongs(exe) or belongs(cwd))) or launcher:
            owned[int(proc.name)] = (stat[19], launcher)
        elif bench:
            others += 1
    return owned, others

def send(pid, identity, sig):
    try:
        stat = (Path('/proc') / str(pid) / 'stat').read_text().rsplit(')', 1)[1].split()
        if stat[19] == identity and stat[0] != 'Z':
            os.kill(pid, sig)
    except ProcessLookupError:
        pass
    except FileNotFoundError:
        pass

stopped = set()
for _ in range(5):
    owned, _ = inspect()
    for pid, (identity, launcher) in owned.items():
        if launcher:
            send(pid, identity, signal.SIGSTOP)
    owned, _ = inspect()
    for pid, (identity, launcher) in owned.items():
        if launcher:
            send(pid, identity, signal.SIGSTOP)
        send(pid, identity, signal.SIGKILL)
        stopped.add((pid, identity))
    time.sleep(1)
    remaining, others = inspect()
    if not remaining:
        time.sleep(2)
        remaining, others = inspect()
        if not remaining:
            break
print(json.dumps({'stopped': len(stopped), 'remaining': len(remaining), 'other_bench': others}))
'''


def stop_node(client):
    rc, out, _ = remote_run(client, ['timeout', '20', 'python3', '-c', STOP, expanded.BASE_JOB], 25)
    return {'error': rc} if rc else json.loads(out)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    hosts = args['hosts']
    assert len(hosts) == len(set(hosts)) == 8
    for name in ('paramiko', 'paramiko.transport'):
        logging.getLogger(name).disabled = True
    secret = password()
    with ThreadPoolExecutor(max_workers=8) as pool:
        rows = list(pool.map(lambda host: runner.execute(host, secret, stop_node), hosts))
    ok = all(row.get('remaining') == 0 for row in rows)
    print(json.dumps({'nodes': rows}, separators=(',', ':')), file=sys.stdout if ok else sys.stderr)
    return int(not ok)


if __name__ == '__main__':
    raise SystemExit(main())
