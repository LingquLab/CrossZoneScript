"""Run 64P BS256 V5 vs V0 performance + Rank0-only profiling comparison (r4) across Pod-A/B/C."""
import json
import sys

import common

RUN_SOURCE = (
    'import subprocess, sys\n'
    f'p = subprocess.run(["python3", "-B", {common.ROOT + "/runtime/controller.py"!r}, "r4"], '
    'capture_output=True, text=True, timeout=3450)\n'
    'sys.stdout.write(p.stdout)\n'
    'sys.stderr.write(p.stderr)\n'
    'raise SystemExit(p.returncode)\n'
)


def main():
    result = common.jump(RUN_SOURCE, 3460)
    print(json.dumps(result))
    return 0 if result.get('pass_') else 1


if __name__ == '__main__':
    raise SystemExit(main())
