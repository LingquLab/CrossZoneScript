#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""读取旧 WRITE 证据并检查原主机的进程与产物；不启动 NPU 测试。"""
import json
import logging
from pathlib import Path
import re
import shlex
import sys

from pod_common import connect
from pod_deploy_build import REMOTE, REVISION

OLD = Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8"
PATTERN = re.compile(r"507035|out of bounds|errorStr|AIX_S_ERROR|aivec error|pc start|current.*pc|error code", re.I)


def main():
    logging.disable(logging.CRITICAL)
    (Path.cwd() / "urma-bench").mkdir(exist_ok=True)
    sys.path.insert(0, str(OLD / "urma-bench" / "ssh-deps"))
    bench = OLD / "urma-bench" / REVISION
    fault = bench / "parallel-write-fault-summary.json"
    if fault.is_file():
        assert fault.stat().st_size < 1048576
        for row in json.loads(fault.read_text(encoding="utf-8"))[:2]:
            print(json.dumps({"saved_fault": {
                "rank": row.get("rank"), "host_index": row.get("host_index"),
                "fields": [r.get("fields", "")[:900] for r in row.get("records", [])
                           if PATTERN.search(r.get("fields", ""))][:10]}}))
    # 只检索已移交会话内的 HCCL 文件，不遍历其他会话。
    evidence = []
    prior_bench = OLD / "urma-bench"
    for directory in [prior_bench, *[p for p in prior_bench.iterdir() if p.is_dir() and re.fullmatch(r"[a-f0-9]{40}", p.name)]]:
        for path in sorted(directory.glob("*hccl*"))[:30]:
            if path.is_file():
                evidence.append({"revision_directory": directory.name, "name": path.name,
                                 "bytes": path.stat().st_size})
    print(json.dumps({"prior_session_hccl_files": evidence[:40]}))
    script = '''import hashlib,json,pathlib,subprocess,sys
root=pathlib.Path(sys.argv[1])
p=subprocess.run(['npu-smi','info','-t','proc-mem','-i','0'],capture_output=True,text=True,timeout=8)
idle=p.returncode==0 and 'No process in device.' in p.stdout and 'Process id' not in p.stdout
processes=[]
for path in pathlib.Path('/proc').glob('[0-9]*/comm'):
    try:
        name=path.read_text().strip()
        if name.startswith(('tilexr_urma','all_reduce_test','hydra_pmi','mpiexec')):
            processes.append({'pid':int(path.parent.name),'name':name})
    except (OSError,ValueError):
        pass
report={'device':0,'occupancy_query_exit':p.returncode,'idle':idle,'test_processes':processes[:24]}
summary=root/'build-summary.json'
if summary.is_file():
    data=json.loads(summary.read_text())
    report['revision']=data.get('revision')
    report['artifact_matches']={}
    for name,digest in data['builds'][0]['artifact_sha256'].items():
        path=root/'install-off'/name
        report['artifact_matches'][name]=path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest()==digest
else:
    report['build_summary_missing']=True
print(json.dumps(report))
'''
    ok = True
    for index in (3, 6):
        client = None
        try:
            client = connect(index)
            command = shlex.join(["timeout", "-k", "3", "25", "python3", "-c", script, REMOTE])
            stdin, out, err = client.exec_command(command, timeout=35)
            stdin.close()
            raw, errors = out.read(24000), err.read(4096)
            assert out.channel.recv_exit_status() == 0 and not errors
            result = json.loads(raw)
            print(json.dumps({"host_index": index, "preflight": result}))
            ok = ok and result['idle'] and not result['test_processes'] and result.get('revision') == REVISION
            ok = ok and bool(result.get('artifact_matches')) and all(result.get('artifact_matches', {}).values())
        except Exception as exc:
            ok = False
            print(json.dumps({"host_index": index, "collection_error": type(exc).__name__}))
        finally:
            if client is not None:
                client.close()
    return 0 if ok else 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({"stage": "saved_evidence", "error_type": type(exc).__name__}))
        raise SystemExit(2)
