"""Use the authorized SSH connection helper; never export connection credentials."""
import json
from pathlib import Path
import runpy
import subprocess

helper = Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
assert helper.is_file(), 'Referenced connection helper unavailable'
pre = list(runpy.run_path(str(helper))['PRE']) + ['-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', '-o', 'ConnectionAttempts=1', '-o', 'ServerAliveInterval=10']
code = Path(__file__).with_name('build_remote.py').read_text()
with Path('ep16-combine-build81.transport.log').open('wb') as log:
    p = subprocess.run(pre + ['root@90.90.93.81', '/usr/bin/python3 -'], input=code.encode(), stdout=log, stderr=subprocess.STDOUT, timeout=1650)
lines = Path('ep16-combine-build81.transport.log').read_text(errors='replace').splitlines()
for line in reversed(lines):
    try:
        result = json.loads(line)
        break
    except ValueError:
        continue
else:
    result = {'status': 'TRANSPORT_OR_BOOTSTRAP_FAILED', 'exit_code': p.returncode}
print(json.dumps(result, ensure_ascii=True))
assert p.returncode == 0, 'Build phase failed; inspect saved state before retry'
