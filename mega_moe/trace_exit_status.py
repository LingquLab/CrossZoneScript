"""Read saved transport errors and check the failed trace's workers on eight hosts."""
from concurrent.futures import ThreadPoolExecutor
import json
import logging
from pathlib import Path
import re
import shlex
import sys

from pod_common import connect
from pod_ep64_status import REMOTE

logging.disable(logging.CRITICAL)
sys.path.insert(0, str(Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8' / 'urma-bench/ssh-deps'))
p = Path.cwd() / 'urma-bench/combine-ab/run-bs256-timer1-ab/stderr.log'
errors = []
if p.is_file():
    assert p.stat().st_size < 65536
    errors = [line[:300] for line in p.read_text(errors='replace').splitlines()[-9:]
              if not re.search(r'password|passwd|token=|secret|authorization', line, re.I)]
probe = r'''
import json, subprocess
p = subprocess.run(['ps','-eo','pid,args'], capture_output=True, text=True, timeout=8)
assert p.returncode == 0
marker = 'megamoe_ep64_timer1_' + '12061350'
rows = [line.split(None,1)[0] for line in p.stdout.splitlines()
        if marker in line and 'python3 -c' not in line]
print(json.dumps({'matching_worker_pids': rows}))
'''

def check(index):
    report = {'pod': index}
    try:
        with connect(index) as client:
            for key, source in (('workers', probe), ('cards', REMOTE)):
                stdin, out, err = client.exec_command(shlex.join(['timeout','-k','2','25','python3','-c',source]), timeout=30)
                stdin.close()
                raw, errors = out.read(8192), err.read(1024)
                assert out.channel.recv_exit_status() == 0 and not errors
                report[key] = json.loads(raw)
    except Exception as exc:
        report['error_type'] = type(exc).__name__
    return report

with ThreadPoolExecutor(max_workers=8) as pool:
    reports = list(pool.map(check, range(8)))
print(json.dumps({'read_only': True, 'saved_transport_error_tail': errors, 'pods': reports}))
assert all('error_type' not in r for r in reports)
