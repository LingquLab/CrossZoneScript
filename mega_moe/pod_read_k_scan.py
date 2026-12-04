#!/usr/bin/env python3
"""在 13 行 READ 校验通过后，按 K 顺序运行 256 行 READ。"""
from pod_read import main

if __name__ == "__main__":
    raise SystemExit(main(sweep=True))
