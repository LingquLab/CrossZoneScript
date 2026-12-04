"""只读查询已授权设备的占用 PID，只导出进程名及任务归属判断。"""
import concurrent.futures
import json
from pathlib import Path
import datetime
import os
import re
import subprocess


def inspect(device):
    row = dict(device=device, state='unknown', processes=[])
    try:
        p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=12)
        text = p.stdout.decode(errors='replace')
        row['query_exit_code'] = p.returncode
        pids = sorted({int(value) for value in re.findall(r'Process id\s*:\s*(\d+)', text)})
        if p.returncode == 0:
            if pids:
                row['state'] = 'busy'
            elif re.search(r'NPU ID\s*:\s*' + str(device) + r'(?:\s|$)', text):
                row['state'] = 'idle'
        for pid in pids[:16]:
            proc = Path('/proc') / str(pid)
            item = dict(pid=pid, host_process_present=proc.exists(), belongs_to_exp_benchmark=None,
                        references_arcvexa_checkout=None)
            try:
                command = (proc / 'cmdline').read_bytes().replace(b'\0', b' ').decode(errors='replace')
                item.update(process_name=(proc / 'comm').read_text().strip()[:60],
                    belongs_to_exp_benchmark='/home/c00996840/ai/exp/.exp-validation/clock-focused' in command,
                    references_arcvexa_checkout='/home/c00996840/ai/ArcVexa' in command)
                if 'OWNED_PATHS' in globals():
                    cwd = str((proc / 'cwd').resolve())
                    item['belongs_to_exp_benchmark'] = any(path in command or cwd == path for path in OWNED_PATHS)
                    ticks = int((proc / 'stat').read_text().rsplit(')', 1)[1].split()[19])
                    boot = int(next(line.split()[1] for line in Path('/proc/stat').read_text().splitlines() if line.startswith('btime ')))
                    item['started_at_utc'] = datetime.datetime.fromtimestamp(boot + ticks / os.sysconf('SC_CLK_TCK'), datetime.timezone.utc).isoformat()
                    ppid = int(next(line.split()[1] for line in (proc / 'status').read_text().splitlines() if line.startswith('PPid:')))
                    parent = Path('/proc') / str(ppid)
                    item['parent_name'] = (parent / 'comm').read_text().strip()[:60] if parent.exists() else None
            except (OSError, ValueError, StopIteration):
                pass
            row['processes'].append(item)
    except Exception as exc:
        row['error_type'] = type(exc).__name__
    return row


if __name__ == '__main__':
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        devices = list(pool.map(inspect, range(8)))
    complete = all(d['state'] in ('idle', 'busy') for d in devices) if 'OWNED_PATHS' in globals() else True
    print(json.dumps(dict(inspection_complete=complete, read_only=True, devices=devices,
                          npu_tests_restarted=False, processes_terminated=False)))
    raise SystemExit(0 if complete else 1)
