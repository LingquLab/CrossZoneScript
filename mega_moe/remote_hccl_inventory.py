#!/usr/bin/env python3
"""只读定位 HCCL Test 构建和证据，查询 URMA 设备，并验证本机单进程启动。"""
import glob
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time


def probe(argv, limit=4000):
    try:
        p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=15)
        return {"exit": p.returncode, "output": p.stdout[:limit].decode("utf-8", "replace"),
                "truncated": len(p.stdout) > limit}
    except Exception as exc:
        return {"error_type": type(exc).__name__}


report = {"urma_devices": probe(["urma_admin", "show", "-b"], limit=6000)}
# 只启动一个无设备访问的 Python 进程，检查现有 Hydra 的 PMI 环境。
report["local_launcher_probe"] = probe(["/home/anaconda3/bin/mpiexec", "-n", "1", "python3", "-c",
    "import os,json; d={k:os.environ.get(k) for k in ['PMI_RANK','PMI_SIZE']}; print(json.dumps(d)); assert d['PMI_RANK']=='0' and d['PMI_SIZE']=='1'"])
roots = [Path("/usr/local/Ascend/cann-9.2.0/tools/hccl_test"),
         Path("/usr/local/Ascend/ascend-toolkit/latest/tools/hccl_test")]
roots += [Path(p) for p in glob.glob("/home/*/cann*/**/tools/hccl_test", recursive=False)]
roots += [Path("/home/00949074/cann/cann-9.1.T560/tools/hccl_test"),
          Path("/home/w60059976/cann0806/cann-9.1.0/tools/hccl_test")]
report["hccl_roots"] = []
seen = set()
for root in roots:
    if not root.is_dir() or str(root.resolve()) in seen:
        continue
    seen.add(str(root.resolve()))
    row = {"path": str(root), "realpath": str(root.resolve()), "entries": sorted(p.name for p in root.iterdir())[:25],
           "all_reduce_binaries": []}
    for directory, dirs, files in os.walk(root):
        depth = len(Path(directory).relative_to(root).parts)
        dirs[:] = [d for d in dirs if depth < 3 and d not in {".git", "CMakeFiles"}]
        if "all_reduce_test" in files:
            p = Path(directory) / "all_reduce_test"
            if os.access(p, os.X_OK) and p.stat().st_size < 67108864:
                row["all_reduce_binaries"].append({"path": str(p), "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
                    "dependencies": probe(["ldd", str(p)], limit=2000)})
    report["hccl_roots"].append(row)
docs = [Path("/root/tilexr_validation/src/docs"), Path("/home/l00848546/TileXR-MoonEP/source/TileXR/docs")]
deadline, searched, evidence = time.monotonic() + 10, 0, []
for root in docs:
    if not root.is_dir():
        continue
    for directory, dirs, files in os.walk(root):
        if time.monotonic() >= deadline or searched >= 1000:
            break
        depth = len(Path(directory).relative_to(root).parts)
        dirs[:] = [d for d in dirs if depth < 4]
        for name in files:
            p = Path(directory) / name
            if p.suffix not in {".md", ".json", ".txt"} or p.stat().st_size > 262144:
                continue
            searched += 1
            text = p.read_text(errors="replace")
            if re.search(r"hccl.?test|资格|qualification", text, re.I):
                lines = [line[:240] for line in text.splitlines() if re.search(
                    r"hccl.?test|资格|qualification|C02-B08-CPU[56]|141\.61\.54\.(180|176)", line, re.I)
                    and not re.search(r"password|passwd|secret|token|密码|密钥", line, re.I)][:4]
                if len(evidence) < 12:
                    evidence.append({"path": str(p), "matching_lines": lines})
report["retained_document_search"] = {"searched_files": searched, "evidence": evidence,
    "budget_exhausted": time.monotonic() >= deadline or searched >= 1000,
    "qualification_test_executed": False}
print(json.dumps(report, ensure_ascii=False))
