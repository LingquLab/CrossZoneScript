"""等待已确认的两次下载结束，然后复用同一环境验证 MC2。"""
import json
import sys

from bootstrap_mc2 import main


if __name__ == '__main__':
    try:
        raise SystemExit(main({'141.62.19.18':3729481,'141.62.19.63':1439981}))
    except Exception as exc:
        print(json.dumps(dict(stage='resume_mc2_driver',error_type=type(exc).__name__)),file=sys.stderr)
        raise SystemExit(1)
