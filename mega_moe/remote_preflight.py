#!/usr/bin/env python3
"""只读采集当前 Pod 节点的设备、版本、启动器及留存资格记录路径。"""
import glob
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time


def probe(argv, timeout=15, limit=7000):
    try:
        result = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                timeout=timeout)
        return {"exit": result.returncode,
                "output": result.stdout[:limit].decode("utf-8", "replace"),
                "truncated": len(result.stdout) > limit}
    except Exception as exc:
        return {"error_type": type(exc).__name__}


report = {"identity": probe(["sh", "-c", "hostname; uname -m; id -u"]),
          "npu_inventory": probe(["npu-smi", "info"]),
          "device0_board": probe(["npu-smi", "info", "-t", "board", "-i", "0"], limit=3000)}
occupancy = probe(["npu-smi", "info", "-t", "proc-mem", "-i", "0"], limit=3000)
occupancy["state"] = "indeterminate"
if occupancy.get("exit") == 0 and not occupancy.get("truncated"):
    text = occupancy["output"]
    if re.search(r"Process id\s*:", text):
        occupancy["state"] = "busy"
    elif re.search(r"NPU ID\s*:\s*0(?:\s|$)", text):
        occupancy["state"] = "idle"
report["device0_process_memory"] = occupancy
report["tools"] = {x: shutil.which(x) for x in
                   ["mpirun", "mpiexec", "srun", "urma_admin", "ubdev", "cmake", "git", "bisheng"]}
report["urma_libraries"] = probe(["sh", "-c",
    "ldconfig -p 2>/dev/null | grep -E 'liburma|libuburma|libhccp|libascend_hal'"], limit=3000)
report["cann_env_scripts"] = sorted(set(glob.glob("/usr/local/Ascend/*/set_env.sh") +
    glob.glob("/usr/local/Ascend/*/latest/set_env.sh")))[:20]
report["versions"] = []
paths = set()
for pattern in ["/usr/local/Ascend/*/version.info", "/usr/local/Ascend/*/latest/version.info",
                "/usr/local/Ascend/*/latest/*/ascend_toolkit_install.info"]:
    paths.update(glob.glob(pattern))
for name in sorted(paths)[:16]:
    try:
        lines = Path(name).read_text(errors="replace").splitlines()
        selected = [x for x in lines if re.match(
            r"^(?:version|version_dir|runtime_version|compiler_version|arch|package|release|innerversion)\s*[:=]",
            x, re.I)][:12]
        report["versions"].append({"path": name, "fields": selected})
    except OSError:
        pass
# 仅按文件名定位记录，不读取日志正文，不遍历虚拟文件系统。
deadline, entries, records, workspaces = time.monotonic() + 15, 0, [], []
for start in [Path("/root"), Path("/home"), Path("/data")]:
    if time.monotonic() >= deadline or entries >= 20000:
        break
    for directory, dirs, files in os.walk(start):
        entries += len(dirs) + len(files)
        if time.monotonic() >= deadline or entries >= 20000:
            break
        depth = len(Path(directory).relative_to(start).parts)
        for name in dirs:
            if re.search(r"tilexr|hccl.?test|superpod", name, re.I):
                workspaces.append(str(Path(directory) / name))
        dirs[:] = [d for d in dirs if depth < 4 and d not in {
            ".git", ".cache", ".local", "node_modules", "site-packages", "proc", "sys", "dev"}]
        for name in files:
            if re.search(r"qualification|hccl.*(?:summary|result)|资格", name, re.I):
                records.append(str(Path(directory) / name))
report["qualification_search"] = {"paths": records[:40], "workspace_candidates": workspaces[:30],
    "depth_limit": 4, "entry_count": entries, "budget_exhausted": time.monotonic() >= deadline or entries >= 20000}
print(json.dumps(report, ensure_ascii=False))
