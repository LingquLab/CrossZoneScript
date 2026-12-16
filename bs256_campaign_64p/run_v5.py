"""Run dual-group-m128-v5 (7e9a9c3, union_sync=v5, dispatch_urma=False) 64P BS256 benchmark (20-min window)."""
import json

import common

RUN_SOURCE = r'''import subprocess, sys
p = subprocess.run([sys.executable, '-B', ROOT_VALUE + '/runtime/controller.py', 'dual_v5', 'r1'],
                   capture_output=True, text=True, timeout=2000)
sys.stdout.write(p.stdout)
if p.returncode != 0 and p.stderr:
    sys.stderr.write(p.stderr[-1500:])
raise SystemExit(p.returncode)
'''.replace('ROOT_VALUE', repr(common.ROOT))


if __name__ == '__main__':
    result = common.jump(RUN_SOURCE, 2040)
    print(json.dumps(result))
    raise SystemExit(0 if result.get('pass_') else 1)
