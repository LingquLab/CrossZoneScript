#!/usr/bin/env python3
"""采集两台 Pod 的 HCCL 运行依赖和启动参数，不启动设备测试。"""
import json
from pod_preflight import main

if __name__ == "__main__":
    try:
        raise SystemExit(main("remote_hccl_ready.py", "hccl-ready"))
    except Exception as exc:
        print(json.dumps({"stage": "hccl_ready_wrapper", "error_type": type(exc).__name__}))
        raise SystemExit(4)
