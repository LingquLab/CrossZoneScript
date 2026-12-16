"""Retry 30-minute (1800s) wait-and-run for dual-group-m128-v5 (7e9a9c3) 64P BS256 V5 (receipt r2)."""
import json

import common
import run_v5

RUN_SOURCE = run_v5.RUN_SOURCE.replace("ONCE_TAG = 'r1'", "ONCE_TAG = 'r2'")


if __name__ == '__main__':
    result = common.jump(RUN_SOURCE, 2600)
    print(json.dumps(result))
    raise SystemExit(0 if result.get('pass_') else 1)
