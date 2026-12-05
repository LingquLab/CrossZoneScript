#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""只读提取本次 WRITE 进程的 HCCL 错误，限制 PID、文件数和输出量。"""
import json
import os
from pathlib import Path
import re
import sys


def excerpt(text, limit):
    lines = []
    for line in text.splitlines():
        if not re.search(r'\[ERROR\]|\bE[HI]\d{4}\b|HCCL.*(?:fail|error)|error.*HCCL', line, re.I):
            continue
        if re.search(r'password|passwd|authorization|bearer|secret|credential|api[_-]?key|https?://[^/\s]+@', line, re.I):
            continue
        clean = ''.join(c for c in line if c.isprintable())[:400]
        if clean not in lines:
            lines.append(clean)
    return lines[:limit], len(lines)


def main():
    root = Path(sys.argv[1])
    log = root / 'write-k1-launch.log'
    text = log.read_bytes()[:262144].decode(errors='replace')
    pids = set(re.findall(r'PID:(\d+)', text))
    errors, count = excerpt(text, 12)
    result = {'launcher_errors': errors, 'launcher_error_count': count, 'task_pids': sorted(pids)}
    bases = [Path.home() / 'ascend/log', Path.home() / '.ascend/log', Path('/var/log/npu')]
    for key in ('ASCEND_PROCESS_LOG_PATH', 'ASCEND_WORK_PATH'):
        value = os.environ.get(key)
        if value:
            bases.append(Path(value))
    directories = []
    for base in bases:
        for path in (base, base / 'debug/plog', base / 'plog', base / 'log/debug/plog'):
            if path.is_dir() and path not in directories:
                directories.append(path)
    result['log_directories'] = [str(p) for p in directories]
    files = []
    for directory in directories:
        with os.scandir(directory) as entries:
            for index, entry in enumerate(entries):
                if index >= 4096:
                    break
                if entry.is_file() and any(pid in re.findall(r'\d+', entry.name) for pid in pids):
                    path = Path(entry.path)
                    if path not in files:
                        files.append(path)
    result['matching_log_files'] = len(files)
    result['process_logs'] = []
    for path in sorted(files)[:8]:
        size = path.stat().st_size
        with path.open('rb') as handle:
            head = handle.read(262144)
            if size > 262144:
                handle.seek(max(262144, size - 786432))
                tail = handle.read(786432)
            else:
                tail = b''
        lines, count = excerpt((head + b'\n' + tail).decode(errors='replace'), 6)
        result['process_logs'].append({'path': str(path), 'bytes': size,
            'truncated': size > 1048576, 'error_count_in_read_window': count, 'errors': lines})
    sdk = Path('/usr/local/Ascend/cann-9.3.0.P257')
    result['hccl_error_enum'] = []
    for relative in ('include/hccl/hccl_types.h', 'include/hccl/hccl_common.h'):
        path = sdk / relative
        if path.is_file():
            for line in path.read_text(errors='replace').splitlines():
                if re.search(r'HCCL_E_\w+\s*=\s*4\b', line):
                    result['hccl_error_enum'].append({'header': str(path), 'declaration': line.strip()[:200]})
    print(json.dumps(result))


if __name__ == '__main__':
    main()
