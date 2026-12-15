"""Execute prepared 409f609 32P BS256 benchmark on first available single-Pod 32P group."""
import json

import common

RUN_SOURCE = r'''import subprocess, sys
p = subprocess.run([sys.executable, '-B', ROOT_VALUE + '/runtime/controller.py'],
                   capture_output=True, text=True, timeout=1100)
sys.stdout.write(p.stdout)
if p.returncode != 0 and p.stderr:
    sys.stderr.write(p.stderr[-1500:])
raise SystemExit(p.returncode)
'''.replace('ROOT_VALUE', repr(common.ROOT))


if __name__ == '__main__':
    result = common.jump(RUN_SOURCE, 1140)
    print(json.dumps(result))
    raise SystemExit(0 if result.get('pass_') else 1)
