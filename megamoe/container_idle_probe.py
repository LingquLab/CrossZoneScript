#!/usr/bin/env python3
# 功能：在任务容器的 PID namespace 内检查进程；排除本检查自身，不访问 NPU。
# 调用关系：Host 编排通过 docker exec 执行；只返回计数，不导出其他进程参数。
import json
import os
from pathlib import Path

current = os.getpid()
others = 0
for path in Path('/proc').iterdir():
    if not path.name.isdigit() or int(path.name) in (1, current):
        continue
    try:
        path.joinpath('comm').read_text()
    except FileNotFoundError:
        continue
    others += 1
init_sleep = Path('/proc/1/comm').read_text().strip() == 'sleep'
print(json.dumps(dict(init_sleep=init_sleep, other_processes=others,
                     idle=init_sleep and others == 0)))
