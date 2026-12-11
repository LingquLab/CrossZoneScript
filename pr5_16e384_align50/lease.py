"""Hold only this task's cooperative host lock, recheck occupancy, then run immediately."""
import fcntl
import json
import os
from pathlib import Path
import select
import shlex
import signal
import subprocess
import sys

from occupancy import inspect_devices

TASK = '/tmp/codex-pr5-ep32-948612e9/pr5-70e9921-16p-bs256-e384-align50'
HOST_TASK = Path('/tmp/codex-pr5-70e9921-16p-e384-align50')
CONTAINER = 'deepep_test_zzy'


def main():
    master, node, run_id = sys.argv[1:4]
    assert node in tuple(map(str, range(2))) and master.startswith('141.61.94.')
    assert all(c.isalnum() or c in '-_' for c in run_id)
    # Complete command is assembled before taking a resource lock.
    cmd = ['docker', 'exec', CONTAINER, '/bin/bash', '-c',
           '. /tmp/codex-pr5-ep32-948612e9/runtime-env.sh >/dev/null 2>&1 && '
           'exec /tmp/codex-pr5-ep32-948612e9/env/bin/python ' + TASK + '/launch.py ' +
           shlex.join([master, node, run_id])]
    with open('/tmp/megamoe-eight-npu.lock', 'a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print('LEASE_BUSY', flush=True)
            return 75
        status = inspect_devices()
        if not status['all_idle']:
            print('LEASE_OCCUPIED ' + json.dumps(status), flush=True)
            return 75
        print('LEASE_READY', flush=True)
        if not select.select([sys.stdin], [], [], 25)[0] or sys.stdin.readline().strip() != 'RUN':
            return 75
        with (HOST_TASK / (run_id + '-node' + node + '.log')).open('w') as log:
            proc = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, timeout=650)
        print('RUN_EXIT ' + str(proc.returncode), flush=True)
        return proc.returncode


if __name__ == '__main__':
    raise SystemExit(main())
