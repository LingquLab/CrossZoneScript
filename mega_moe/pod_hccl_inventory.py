#!/usr/bin/env python3
"""复用密码连接，定位当前 CANN 的 HCCL Test 及留存文档证据。"""
import json
from pod_preflight import main

if __name__ == "__main__":
    try:
        raise SystemExit(main("remote_hccl_inventory.py", "hccl-inventory"))
    except Exception as exc:
        print(json.dumps({"stage": "hccl_inventory_wrapper", "error_type": type(exc).__name__}))
        raise SystemExit(4)
