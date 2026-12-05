#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""构建固定修复版本，成功后执行同一个 EP16 WRITE K1 功能用例。"""
from build_via_bridge import main as build
from run_functional import main as run


if __name__ == '__main__':
    result = build()
    if result == 0:
        result = run()
    raise SystemExit(result)
