"""Retry 409f609 (m128_v0) 64P BS256 with 15s stability anti-collision guard (receipt r2)."""
import json

import common
import run_v5

RUN_SOURCE = (
    run_v5.RUN_SOURCE
    .replace("BRANCH = 'dual_v5'", "BRANCH = 'm128_v0'")
    .replace("ONCE_TAG = 'r1'", "ONCE_TAG = 'r2'")
)


if __name__ == '__main__':
    result = common.jump(RUN_SOURCE, 2040)
    print(json.dumps(result))
    raise SystemExit(0 if result.get('pass_') else 1)
