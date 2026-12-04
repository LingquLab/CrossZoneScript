#!/usr/bin/env python3
"""在当前进程加载 CANN，查询工具版本，并定位已有 HCCL 资格证据。"""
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


report = {}
report["loaded_cann"] = probe(["bash", "-c",
    "source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 || exit; "
    "printf 'ASCEND_HOME_PATH=%s\\n' \"${ASCEND_HOME_PATH:-}\"; "
    "command -v bisheng; bisheng --version; command -v ccec; command -v mpiexec"])
report["launcher_version"] = probe(["/home/anaconda3/bin/mpiexec", "--version"], limit=2500)
report["urma_help"] = probe(["urma_admin", "--help"], limit=3500)
report["urma_packages"] = probe(["sh", "-c",
    "rpm -qa --qf '%{NAME} %{VERSION}-%{RELEASE}\\n' | grep -Ei '(^|[-_])(urma|ubcore|uburma)'"], limit=1500)
roots = [Path("/root/tilexr_validation"), Path("/home/tilexr_runs"),
         Path("/home/tilexr_partition_wave_128p_20260814"),
         Path("/home/tilexr_deploy_10f17d74dc7_b131_64nodes_20260814_v1"),
         Path("/home/tilexr_deploy_pr88_b4f03a5_80nodes_20260814")]
deadline, entries, matches, excerpts = time.monotonic() + 20, 0, [], []
report["root_entries"] = {}
for root in roots:
    if not root.is_dir():
        continue
    try:
        report["root_entries"][str(root)] = sorted(p.name for p in root.iterdir())[:30]
    except OSError:
        continue
    for directory, dirs, files in os.walk(root):
        if time.monotonic() >= deadline or entries >= 20000:
            break
        depth = len(Path(directory).relative_to(root).parts)
        dirs[:] = [d for d in dirs if depth < 6 and d not in {
            ".git", "3rdparty", "reference", "src", "source", "include", "node_modules", "CMakeFiles"}
            and not d.startswith(("build", "install"))]
        entries += len(dirs) + len(files)
        for name in files:
            path = Path(directory) / name
            relevant = bool(re.search(r"hccl|qualification|资格", str(path.relative_to(root)), re.I))
            if relevant:
                matches.append(str(path))
            elif name.lower().endswith((".md", ".json")) and re.search(r"summary|report|result|readme|baseline", name, re.I):
                relevant = True
            if not relevant or len(excerpts) >= 12 or path.suffix.lower() not in {".md", ".txt", ".log", ".json"}:
                continue
            try:
                if path.stat().st_size > 262144:
                    continue
                lines = path.read_text(errors="replace").splitlines()
                selected = [line[:240] for line in lines if re.search(r"hccl|qualification|aiv_only|资格", line, re.I)
                    and not re.search(r"password|passwd|secret|token|密码|密钥", line, re.I)][:4]
                if selected:
                    excerpts.append({"path": str(path), "matching_lines": selected})
            except OSError:
                continue
report["qualification_search"] = {"paths": matches[:50], "excerpts": excerpts,
    "entry_count": entries, "budget_exhausted": time.monotonic() >= deadline or entries >= 20000,
    "not_found_is_not_absence": True}
print(json.dumps(report, ensure_ascii=False))
