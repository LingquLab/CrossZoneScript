#!/usr/bin/env python3
"""用同一 READ/single 用例确认时钟域能否附加到数据域已初始化的 RA。"""
from pod_pair13 import main

if __name__ == "__main__":
    raise SystemExit(main(attach_probe=True))
