#!/usr/bin/env python3
"""复用密码连接，检查工具链并缩小留存资格记录的搜索范围。"""
import json
from pod_preflight import main

if __name__ == "__main__":
    try:
        raise SystemExit(main("remote_qualification.py", "qualification-discovery"))
    except Exception as exc:
        print(json.dumps({"stage": "qualification_wrapper", "error_type": type(exc).__name__}))
        raise SystemExit(4)
