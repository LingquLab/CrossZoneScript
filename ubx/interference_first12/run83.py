"""Run the prepared foreground test and return compact verified measurements."""
import json
from pathlib import Path
import subprocess

root = '/root/ubx-interference-first12-8313b9fb95d0'
script = ('set -e\n. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh >/dev/null 2>&1\n'
          'export LD_LIBRARY_PATH=/root/ubx-intra-forward-aebbbdff8495/install/lib:/root/ubx-intra-forward-aebbbdff8495/install/lib64:${LD_LIBRARY_PATH:-}\n'
          'python3 ' + root + '/remote_run.py\n')
result = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=15',
                         'root@90.90.93.83', 'bash -s'], input=script.encode(), capture_output=True, timeout=850)
Path('interference-first12-run.stdout.log').write_bytes(result.stdout)
Path('interference-first12-run.stderr.log').write_bytes(result.stderr)
if result.returncode:
    print(json.dumps({'exit': result.returncode, 'root': root, 'stderr': result.stderr.decode(errors='replace')[-1500:]}))
else:
    print(json.dumps(json.loads(result.stdout.decode()), separators=(',', ':')))
raise SystemExit(result.returncode)
