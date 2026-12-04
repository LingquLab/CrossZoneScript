#!/usr/bin/env python3
"""在同一对 Pod 卡上比较 READ batch 与 coalesce 的延迟和带宽。"""
from pod_simt_ub_read_run import main

if __name__ == "__main__":
    raise SystemExit(main(compare=True))
