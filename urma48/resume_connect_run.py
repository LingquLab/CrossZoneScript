#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""确认前次仅认证失败后恢复部署和首批用例，不重复已有构建或设备执行。"""
from deploy_run import main

if __name__ == '__main__':
    raise SystemExit(main(resume_connect=True))
