"""只读查询已授权设备的占用 PID，只导出进程名及任务归属判断。"""
import concurrent.futures
import json
from pathlib import Path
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
            except OSError:
                pass
            row['processes'].append(item)
    except Exception as exc:
        row['error_type'] = type(exc).__name__
    return row


if __name__ == '__main__':
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        devices = list(pool.map(inspect, range(8)))
    print(json.dumps(dict(inspection_complete=True, read_only=True, devices=devices,
                          npu_tests_restarted=False, processes_terminated=False)))
