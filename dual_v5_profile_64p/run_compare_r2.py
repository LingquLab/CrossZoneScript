"""Retry 64P BS256 comparison (r2): dual_v5 profile + m128_v0 baseline + m128_v0 profile (Rank0-only)."""
import json
import sys

import common

RUN_SOURCE = r'''import subprocess, sys
p = subprocess.run([sys.executable, '-B', ROOT_VALUE + '/runtime/controller.py', 'r2'],
                   capture_output=True, text=True, timeout=3400)
sys.stdout.write(p.stdout)
if p.returncode != 0 and p.stderr:
    sys.stderr.write(p.stderr[-1500:])
raise SystemExit(p.returncode)
'''.replace('ROOT_VALUE', repr(common.ROOT))


if __name__ == '__main__':
    result = common.jump(RUN_SOURCE, 3460)
    if not result.get('pass_'):
        sys.stderr.write(json.dumps(result)[-2500:] + '\n')
        raise SystemExit(1)
    print(json.dumps(result))
    raise SystemExit(0)
