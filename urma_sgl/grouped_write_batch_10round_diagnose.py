"""汇总本次全量批处理的各节点首个失败阶段和残留进程。"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from ipaddress import IPv4Address
import json
import logging
from pathlib import Path

from deploy import password, remote_run
import grouped_write_batch_10round_build as build
import selected_matrix as runner


HIDDENS = (5120, 2560, 2048, 3584, 4096, 7168, 8192, 10240)
STAGE = Path.cwd() / ("urma-64clos-batch-10round-run-" + "-".join(map(str, HIDDENS)))
INSPECT = r'''
from collections import Counter
import json
import os
from pathlib import Path
import re
import sys

job, sizes, node, start, end = sys.argv[1:]
root = Path(job)
node, start, end = int(node), int(start), int(end)
prefix = 'batch-' + sizes.replace(',', '_') + '-'
binary = str(root / 'build/urma_sgl/urma_bench')
active_bench = 0
active_launcher = 0
for proc in Path('/proc').iterdir():
    if not proc.name.isdigit():
        continue
    try:
        exe = os.readlink(proc / 'exe')
        if exe == binary:
            active_bench += 1
        elif Path(exe).name.startswith(('python', 'bash', 'timeout', 'flock')):
            argv = (proc / 'cmdline').read_bytes().decode(errors='replace').split('\0')
            shell_launcher = 'write-batch' in argv and job in argv and sizes in argv
            python_launcher = '--hiddens' in argv and sizes in argv and (
                os.readlink(proc / 'cwd').startswith(job + '/' + prefix))
            if shell_launcher or python_launcher:
                active_launcher += 1
    except OSError:
        pass

rank0 = 8 * node
candidates = []
for path in root.glob(prefix + '*'):
    log = path / 'batch-logs' / f'rank{rank0}.log'
    if log.is_file() and start - 120 <= log.stat().st_mtime <= end + 120:
        candidates.append(path)
summary = {'active_bench': active_bench, 'active_launcher': active_launcher, 'matched_runs': len(candidates)}
if len(candidates) == 1:
    stages = {
        'aclInit': 'acl_init', 'aclrtSetDevice': 'set_device', 'aclrtMalloc': 'device_alloc',
        '创建 communicator': 'communicator', '注册 MR': 'mr_register',
        '同步 rank': 'rank_barrier', '交换时钟训练状态': 'clock_training',
        '等待时钟采样': 'clock_sample', '分发公共开跑时刻': 'clock_start',
        '等待整轮 CQ 排空': 'cq_drain', '交换 rank 耗时': 'timing_exchange',
        '交换每 rank 账本': 'ledger_exchange', 'payload': 'payload',
    }
    passed, errors = [], Counter()
    first, last = None, None
    key_pattern = re.compile(r'h\d+-(?:64|128|256|512)-write-[1-4]-(?:group32p|flat64p)')
    for rank in range(rank0, rank0 + 8):
        log = candidates[0] / 'batch-logs' / f'rank{rank}.log'
        if not log.is_file():
            continue
        count = 0
        with log.open(encoding='utf-8', errors='replace') as stream:
            for line in stream:
                if rank == 0 and line.startswith('URMA_CASE_BEGIN '):
                    key = line.removeprefix('URMA_CASE_BEGIN ').strip()
                    if key_pattern.fullmatch(key):
                        first, last = first or key, key
                elif line.startswith('URMA_CASE_PASS '):
                    count += 1
                elif line.startswith('FAIL '):
                    stage = next((label for key, label in stages.items() if key in line), 'other')
                    code = re.search(r'\bcode=(\d{1,10})\b', line)
                    errors[stage + (':' + code[1] if code else '')] += 1
        passed.append(count)
    summary.update(rank_logs=len(passed), passed_range=[min(passed), max(passed)] if passed else None,
                   failures=dict(errors.most_common(5)), first_case=first, last_case=last)
print(json.dumps(summary, separators=(',', ':')))
'''


def inspect_node(client, index, start, end):
    sizes = ",".join(map(str, HIDDENS))
    command = ["timeout", "45", "python3", "-c", INSPECT, build.JOB, sizes, str(index), str(start), str(end)]
    rc, output, _ = remote_run(client, command, 50)
    return {"exit": rc} if rc else json.loads(output)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    hosts = [str(IPv4Address(host)) for host in args["hosts"]]
    assert len(hosts) == len(set(hosts)) == 8
    logging.getLogger("paramiko").disabled = True
    logging.getLogger("paramiko.transport").disabled = True
    events = [json.loads(line) for line in (STAGE / "progress.jsonl").read_text(encoding="utf-8").splitlines()]
    start = next(row["utc_epoch"] for row in reversed(events) if row.get("stage") == "running_batch")
    end = events[-1]["utc_epoch"]
    secret = password()
    index = args.get("node_index")
    if index is not None:
        assert type(index) is int and 0 <= index < len(hosts)
        node = runner.execute(hosts[index], secret, inspect_node, index, start, end)
        print(json.dumps({"node_index": index, **node}, separators=(",", ":")))
        return
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(runner.execute, host, secret, inspect_node, index, start, end)
                   for index, host in enumerate(hosts)]
        nodes = [future.result() for future in futures]
    for index, node in enumerate(nodes):
        if node.get("error") == "AuthenticationException":
            nodes[index] = runner.execute(hosts[index], secret, inspect_node, index, start, end)
    log_bytes = [(STAGE / f"batch-node{index}.log").stat().st_size
                 if (STAGE / f"batch-node{index}.log").is_file() else None for index in range(8)]
    print(json.dumps({"nodes": nodes, "local_node_log_bytes": log_bytes}, separators=(",", ":")))


if __name__ == "__main__":
    main()
