#!/usr/bin/env python3
"""Step 1 (Green): Probe ModelArts 16-node job, verify 8 target workers (0..3, 8..11),
check NPU occupancy, CANN/TileXR presence, and initialize hybrid NFS + /tmp workspace."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
TARGET_WORKERS = ["worker-0", "worker-1", "worker-2", "worker-3",
                  "worker-8", "worker-9", "worker-10", "worker-11"]


def load_ma_module():
    candidates = [
        Path.home() / ".agents" / "skills" / "modelarts-worker-ssh" / "scripts" / "modelarts_workers.py",
        HERE / "modelarts_workers.py",
    ]
    for path in candidates:
        if path.is_file():
            spec = importlib.util.spec_from_file_location("modelarts_workers", str(path))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod, str(path)
    raise RuntimeError("modelarts_workers.py not found")


def main() -> int:
    ma, ma_src = load_ma_module()
    job_text = (HERE / "job_page.txt").read_text(encoding="utf-8")
    parsed = ma.parse_job_text(job_text)
    key_file = ma.find_key_file(parsed["key_pair"], None)

    # 1. Connect & discover all workers' SSH endpoints and NFS mounts
    conn = ma.run_remote(parsed, key_file, (30000, 31000), 32000,
                         exec_cmd=None, selected_workers=None, timeout=120)
    if not conn.get("all_ok"):
        out = {
            "status": "CONNECT_INCOMPLETE",
            "job_id": parsed["job_id"],
            "workers": [
                {"name": w["name"], "ok": w.get("ok"), "ssh_target": w.get("ssh_target"),
                 "ssh_port": w.get("ssh_port"), "npu_count": w.get("npu_count"),
                 "err": (w.get("err") or "")[:120]}
                for w in conn.get("workers", [])
            ],
            "shared_nfs_mounts": conn.get("shared_nfs_mounts", []),
        }
        print(json.dumps(out, ensure_ascii=False))
        return 1

    # 2. Initialize conflict-free hybrid workspace under admin
    ws = ma.init_hybrid_workspace(
        parsed, key_file, (30000, 31000), 32000,
        workspace_user="admin", namespace="tilexr", explicit_nfs_mount=None, timeout=120,
    )
    layout = ws["layout"]
    nfs_mount = layout["nfs_mount"]

    # 3. Check NPU process occupancy on all 8 target workers
    occ_cmd = (
        "python3 -c 'import subprocess, json, re; "
        "p = subprocess.run([\"npu-smi\", \"info\"], capture_output=True, text=True); "
        "txt = p.stdout; "
        "procs = [ln.strip() for ln in txt.splitlines() if re.search(r\"\\|\\s*\\d+\\s+\\d+\\s+\\|\\s*\\d+\\s*\\|\", ln)]; "
        "print(json.dumps({\"rc\": p.returncode, \"proc_count\": len(procs), \"sample\": procs[:4]}))'"
    )
    occ_res = ma.run_remote(parsed, key_file, (30000, 31000), 32000,
                            exec_cmd=occ_cmd, selected_workers=TARGET_WORKERS, timeout=90)
    occ_summary = []
    for w in occ_res.get("workers", []):
        if w["name"] not in TARGET_WORKERS:
            continue
        raw = (w.get("stdout") or "").strip().splitlines()
        parsed_occ = {}
        for ln in reversed(raw):
            if ln.startswith("{") and ln.endswith("}"):
                try:
                    parsed_occ = json.loads(ln)
                    break
                except ValueError:
                    pass
        occ_summary.append({
            "name": w["name"],
            "ssh_target": w.get("ssh_target"),
            "ssh_port": w.get("ssh_port"),
            "npu_count": w.get("npu_count"),
            "exec_ok": w.get("exec_ok"),
            "proc_count": parsed_occ.get("proc_count", -1),
            "sample": parsed_occ.get("sample", []),
        })

    # 4. Inspect CANN, bisheng, cmake, git, worker-0 IPv4, and existing TileXR repos on worker-0
    env_cmd = (
        "python3 -c 'import glob, json, os, shutil, subprocess\n"
        "def run(c):\n"
        "  p = subprocess.run(c, shell=True, capture_output=True, text=True)\n"
        "  return p.stdout.strip().splitlines()[:3]\n"
        "cann_candidates = sorted(set(\n"
        "  glob.glob(\"/usr/local/Ascend/ascend-toolkit/latest\") +\n"
        "  glob.glob(\"/usr/local/Ascend/cann*\") +\n"
        "  glob.glob(\"/usr/local/Ascend/ascend-toolkit/9*\") +\n"
        "  ([os.environ[\"ASCEND_HOME_PATH\"]] if os.environ.get(\"ASCEND_HOME_PATH\") else [])\n"
        "))\n"
        "tilexr_dirs = sorted(set(\n"
        "  glob.glob(\"" + nfs_mount + "/tilexr/workspaces/*/repos/*TileXR*\") +\n"
        "  glob.glob(\"" + nfs_mount + "/tilexr/workspaces/*/installs/*\") +\n"
        "  glob.glob(\"" + nfs_mount + "/*TileXR*\") +\n"
        "  glob.glob(\"/home/ma-user/*TileXR*\") +\n"
        "  glob.glob(\"/root/*TileXR*\")\n"
        "))[:12]\n"
        "print(json.dumps({\n"
        "  \"hostname\": run(\"hostname\"),\n"
        "  \"ips\": run(\"hostname -I\"),\n"
        "  \"env_ascend\": os.environ.get(\"ASCEND_HOME_PATH\", \"\"),\n"
        "  \"cann_candidates\": cann_candidates,\n"
        "  \"bisheng\": shutil.which(\"bisheng\") or \"\",\n"
        "  \"cmake\": run(\"cmake --version\"),\n"
        "  \"git\": run(\"git --version\"),\n"
        "  \"tilexr_dirs\": tilexr_dirs,\n"
        "  \"gh_reach\": run(\"git ls-remote --heads https://github.com/LingquLab/TileXR.git feat/shared-core-urma-mem-dispatch 2>&1 | head -n 2\"),\n"
        "}, ensure_ascii=False))'"
    )
    w0_res = ma.run_remote(parsed, key_file, (30000, 31000), 32000,
                           exec_cmd=env_cmd, selected_workers=["worker-0"], timeout=90)
    w0_info = {}
    for w in w0_res.get("workers", []):
        if w["name"] == "worker-0":
            for ln in reversed((w.get("stdout") or "").strip().splitlines()):
                if ln.startswith("{") and ln.endswith("}"):
                    try:
                        w0_info = json.loads(ln)
                        break
                    except ValueError:
                        pass

    out = {
        "status": "OK",
        "job_id": parsed["job_id"],
        "ma_module": Path(ma_src).name,
        "nfs_mount": nfs_mount,
        "run_dir": layout["run_dir"],
        "repos_dir": layout["repos_dir"],
        "installs_dir": layout["installs_dir"],
        "local_root": layout["local_root"],
        "target_workers": occ_summary,
        "worker0_env": w0_info,
    }
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
