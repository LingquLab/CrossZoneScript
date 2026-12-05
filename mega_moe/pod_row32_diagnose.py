#!/usr/bin/env python3
"""只读收集 row32 WRITE 首次失败边界，不启动测试。"""
import argparse
import json
import logging
from pathlib import Path
import re
import sys

from pod_ep64_mte_read import connect_hosts
from pod_row32_run import command


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    parser.parse_args()
    logging.disable(logging.CRITICAL)
    old = Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8"
    sys.path.insert(0, str(old / "urma-bench" / "ssh-deps"))
    root = Path.cwd() / "urma-bench" / "64f92343f20984688c567bec0ed493ac7af12ef6" / "pod-row32-run"
    local = []
    for node in range(8):
        path = root / f"cq-node{node}.jsonl"
        if path.exists():
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if "name" in row:
                    local.append({k: row.get(k) for k in ("node", "name", "passed", "error")})
    print(json.dumps({"saved_case_failures": local}), flush=True)
    connected = {}
    probe = r'''import json,re
from pathlib import Path
root=Path('/tmp/mega-moe-ceab9981-row32-run-64f92343')
rows=[]
for rank in (0,1,7):
 p=root/'results'/'write_cq_timing'/('rank'+str(rank)+'.log')
 if not p.exists():
  rows.append({'rank':rank,'log_exists':False}); continue
 lines=p.read_text(errors='replace').splitlines()
 matches=[line[:500] for line in lines if re.search(r'FAIL|[Ee]rror|[Ff]ailed|[Tt]imeout|status=-|[Ii]nvalid|[Mm]ismatch',line)]
 rows.append({'rank':rank,'bytes':p.stat().st_size,'case_begin':sum(x.startswith('URMA_CASE_BEGIN ') for x in lines),'case_pass':sum(x.startswith('URMA_CASE_PASS ') for x in lines),'first_error_lines':matches[:6],'last_error_lines':matches[-3:]})
p=root/'cq-node0.stderr'
stderr={'exists':p.exists()}
if p.exists():
 lines=p.read_text(errors='replace').splitlines()
 stderr.update(bytes=p.stat().st_size,error_lines=[x[:500] for x in lines if re.search(r'Error|FAIL|failed|Timeout',x)][:6])
active=0
for p in Path('/proc').glob('[0-9]*/cmdline'):
 try: args=p.read_bytes().split(b'\0')
 except OSError: continue
 if args and args[0].endswith(b'/urma_bench') and any(x.startswith(str(root).encode()+b'/') for x in args): active+=1
print(json.dumps({'node':0,'rank_logs':rows,'stderr':stderr,'owned_benchmark_processes':active}))
'''
    try:
        clients = connect_hosts(connected, (0,))
        print(command(clients[0], ["python3", "-c", probe], 45).decode(), end="", flush=True)
    finally:
        for client in connected.values():
            client.close()


if __name__ == "__main__":
    main()
