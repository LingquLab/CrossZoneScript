#!/usr/bin/env python3
"""Phase 0: initialize hybrid workspace and inspect 16-worker cluster readiness."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

SCRIPT_DIR = str(Path(__file__).resolve().parent)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import modelarts_workers  # noqa: E402

EXTRA_KEY_DIR = Path(r"D:\work\盘古训练关键问题\pem")

JOB_TEXT = """作业ID
a9d147ce-9c23-4b7c-b9de-6c8f9058cc22
SSH 远程开发
密钥对public_huabei3_fp8
ssh://root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com:31634
工作目录
/home/ma-user/modelarts/user-job-dir
实例数
16
计算节点信息
worker-0: 12.16.30.254
worker-1: 12.16.32.244
worker-2: 12.16.35.252
worker-3: 12.16.47.4
worker-4: 12.16.12.94
worker-5: 12.16.50.86
worker-6: 12.16.61.210
worker-7: 12.16.62.207
worker-8: 12.16.4.96
worker-9: 12.16.4.216
worker-10: 12.16.46.162
worker-11: 12.16.55.211
worker-12: 12.16.29.193
worker-13: 12.16.19.194
worker-14: 12.16.21.62
worker-15: 12.16.21.155
"""

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _clean(value: object, limit: int = 240, key_file: Path | None = None) -> str:
    text = str(value or "")
    scrubs: list[str] = [str(EXTRA_KEY_DIR), str(EXTRA_KEY_DIR).replace("\\", "/")]
    if key_file is not None:
        scrubs.extend([str(key_file), str(key_file).replace("\\", "/"), key_file.name])
    for needle in scrubs:
        if needle:
            text = text.replace(needle, "<key>")
    text = CTRL_RE.sub(" ", text).replace("\r\n", "\n").replace("\r", "\n")
    return text.strip()[:limit]


def _find_key(key_name: str) -> Path | None:
    search_dirs: list[Path] = [EXTRA_KEY_DIR, Path.home() / ".ssh"]
    up = os.environ.get("USERPROFILE")
    if up:
        alt = Path(up) / ".ssh"
        if alt not in search_dirs:
            search_dirs.append(alt)
    found = modelarts_workers.find_private_key(key_name, search_dirs)
    if found is not None:
        return found
    if not EXTRA_KEY_DIR.is_dir():
        return None
    files = [p for p in sorted(EXTRA_KEY_DIR.iterdir()) if p.is_file() and not p.name.lower().endswith(".pub")]
    pems = [p for p in files if p.name.lower().endswith(".pem")]
    for p in files:
        ln = p.name.lower()
        if "huabei3" in ln and "fp8" in ln:
            return p
    for p in files:
        if "huabei3" in p.name.lower():
            return p
    if len(pems) == 1:
        return pems[0]
    return None


def _parse_npu_busy(output: str) -> dict:
    in_proc = False
    proc_lines = []
    no_proc_msg = False
    for raw in output.splitlines():
        line = raw.strip()
        if "Process id" in line:
            in_proc = True
            continue
        if in_proc:
            if "No running processes found" in line:
                no_proc_msg = True
                continue
            if line.startswith("|") and not line.startswith("|=") and not line.startswith("+"):
                cols = [c.strip() for c in line.strip("|").split("|")]
                if cols and any(c for c in cols):
                    # Process rows have NPU ID (e.g. "0 0" or "0") in col 0 and PID in col 1
                    toks = line.strip("|").split()
                    if len(toks) >= 3 and any(t.isdigit() for t in toks[:2]):
                        proc_lines.append(" ".join(toks[:5])[:80])
    return {"proc_count": len(proc_lines), "no_proc_banner": no_proc_msg, "sample": proc_lines[:4]}


def _emit_ok(payload: dict) -> int:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


def _emit_err(payload: dict) -> int:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if len(raw.encode("utf-8")) > 2400:
        raw = raw.encode("utf-8")[:2400].decode("utf-8", errors="ignore")
    sys.stderr.write(raw + "\n")
    sys.stderr.flush()
    return 1


def main() -> int:
    parsed = modelarts_workers.parse_job_text(JOB_TEXT)
    key_file = _find_key(parsed.get("key_pair") or "")
    if key_file is None:
        return _emit_err({"ok": False, "stage": "find_key", "error": "private_key_not_found"})

    try:
        ws = modelarts_workers.init_hybrid_workspace(
            parsed=parsed,
            key_file=key_file,
            port_range=(30000, 30200),
            fallback_end=31000,
            workspace_user="l00826879",
            namespace="tilexr",
            explicit_nfs_mount="/mnt/sfsturbo",
            timeout=120,
        )
    except Exception as exc:
        return _emit_err({"ok": False, "stage": "init_workspace", "error": f"{type(exc).__name__}: {_clean(exc, 300, key_file)}"})

    # Per-worker read-only check: host IP, NPU process table, SuperPoD/cabinet info
    worker_cmd = (
        "echo __HIP__${MA_CURRENT_HOST_IP:-none}; "
        "echo __LIP__$(hostname -I 2>/dev/null | awk '{print $1}'); "
        "echo __SUPER__$(npu-smi info -t super-pod-info -i 0 2>/dev/null | grep -iE 'super|server|chassis|pod|id|index' | tr '\\n' ';' | cut -c1-160 || true); "
        "echo __NPUSMI__; "
        "npu-smi info 2>&1 || true"
    )
    try:
        wres = modelarts_workers.run_remote(
            parsed=parsed,
            key_file=key_file,
            port_range=(30000, 30200),
            fallback_end=31000,
            exec_cmd=worker_cmd,
            selected_workers=None,
            timeout=90,
        )
    except Exception as exc:
        return _emit_err({"ok": False, "stage": "worker_inspect", "error": f"{type(exc).__name__}: {_clean(exc, 300, key_file)}"})

    workers_summary = []
    for w in wres.get("workers") or []:
        out = w.get("stdout") or ""
        hip = ""
        lip = ""
        sup = ""
        smi_lines = []
        in_smi = False
        for ln in out.splitlines():
            if in_smi:
                smi_lines.append(ln)
            elif ln.startswith("__HIP__"):
                hip = ln[len("__HIP__"):].strip()
            elif ln.startswith("__LIP__"):
                lip = ln[len("__LIP__"):].strip()
            elif ln.startswith("__SUPER__"):
                sup = ln[len("__SUPER__"):].strip()[:160]
            elif ln == "__NPUSMI__":
                in_smi = True
        npu_info = _parse_npu_busy("\n".join(smi_lines))
        workers_summary.append({
            "name": w.get("name"),
            "ok": bool(w.get("ok")),
            "host_ip": hip,
            "local_ip": lip,
            "super_pod": _clean(sup, 160, key_file),
            "npu_proc_count": npu_info["proc_count"],
            "npu_no_proc_banner": npu_info["no_proc_banner"],
            "npu_proc_sample": npu_info["sample"],
        })

    # worker-0 detailed toolchain / storage / GitHub reachability check
    w0_cmd = (
        "echo __CANN__; ls -d /usr/local/Ascend/cann* /usr/local/Ascend/ascend-toolkit* 2>/dev/null | head -n 20 || true; "
        "echo __TOOLS__; for t in cmake ninja bisheng g++ git ccache python3; do echo \"$t=$(command -v $t || echo MISSING)\"; done; "
        "echo __NPROC__$(nproc 2>/dev/null || echo 0); "
        "echo __DF__; df -h /tmp /mnt/sfsturbo 2>/dev/null | tail -n +2 || true; "
        "echo __NFS_TOP__; ls -1 /mnt/sfsturbo/tilexr 2>/dev/null | head -n 30 || true; "
        "echo __REPOS__; ls -1 /mnt/sfsturbo/tilexr/workspaces/l00826879/repos 2>/dev/null | head -n 30 || true; "
        "echo __PKGS__; ls -1 /mnt/sfsturbo/tilexr/shared/pkgs 2>/dev/null | head -n 30 || true; "
        "echo __USERDIR__; ls -la /home/ma-user/modelarts/user-job-dir 2>/dev/null | head -n 20 || true; "
        "echo __GH__; if timeout 8 git ls-remote --heads https://github.com/LingquLab/TileXR.git perf/urma-alltoall-8p-fullmesh >/dev/null 2>&1; then echo 1; else echo 0; fi"
    )
    try:
        w0res = modelarts_workers.run_remote(
            parsed=parsed,
            key_file=key_file,
            port_range=(30000, 30200),
            fallback_end=31000,
            exec_cmd=w0_cmd,
            selected_workers=["worker-0"],
            timeout=60,
        )
    except Exception as exc:
        return _emit_err({"ok": False, "stage": "worker0_inspect", "error": f"{type(exc).__name__}: {_clean(exc, 300, key_file)}"})

    w0_raw = ""
    if w0res.get("workers"):
        w0_raw = w0res["workers"][0].get("stdout") or ""

    sections: dict[str, list[str]] = {}
    cur = "misc"
    nproc = ""
    w0_gh = ""
    for ln in w0_raw.splitlines():
        if ln.startswith("__NPROC__"):
            nproc = ln[len("__NPROC__"):].strip()
        elif ln == "__GH__":
            cur = "gh"
        elif ln.startswith("__") and ln.endswith("__"):
            cur = ln.strip("_").lower()
            sections.setdefault(cur, [])
        else:
            sections.setdefault(cur, []).append(ln)
    if sections.get("gh"):
        w0_gh = sections["gh"][-1].strip()

    # Green-local GitHub & clone check
    git_bin = shutil.which("git")
    green_gh_ok = False
    green_gh_err = ""
    if git_bin:
        try:
            gp = subprocess.run(
                [git_bin, "ls-remote", "--heads", "https://github.com/LingquLab/TileXR.git", "perf/urma-alltoall-8p-fullmesh"],
                capture_output=True,
                text=True,
                timeout=15,
            )
            green_gh_ok = gp.returncode == 0
            if not green_gh_ok:
                green_gh_err = _clean(gp.stderr, 160, key_file)
        except Exception as exc:
            green_gh_err = _clean(exc, 160, key_file)

    local_clones = []
    cwd = Path.cwd()
    for base in (cwd, cwd.parent):
        try:
            if not base.is_dir():
                continue
            for item in sorted(base.iterdir()):
                if item.is_dir() and "tilexr" in item.name.lower():
                    local_clones.append({"name": item.name, "has_git": (item / ".git").exists()})
        except OSError:
            pass
        if len(local_clones) >= 20:
            break

    layout = ws.get("layout") or {}
    payload = {
        "ok": bool(ws.get("all_ok")) and bool(w0res.get("all_ok")),
        "workspace": {
            "all_ok": bool(ws.get("all_ok")),
            "run_dir": layout.get("run_dir"),
            "repos_dir": layout.get("repos_dir"),
            "shared_pkgs_dir": layout.get("shared_pkgs_dir"),
            "local_tmp_root": layout.get("local_tmp_root"),
        },
        "worker0": {
            "ok": bool(w0res.get("all_ok")),
            "nproc": nproc,
            "cann": sections.get("cann", []),
            "tools": sections.get("tools", []),
            "df": sections.get("df", []),
            "nfs_top": sections.get("nfs_top", []),
            "repos": sections.get("repos", []),
            "pkgs": sections.get("pkgs", []),
            "user_dir": sections.get("userdir", [])[:20],
            "github_ok": w0_gh == "1",
        },
        "green": {
            "git_found": bool(git_bin),
            "github_ok": green_gh_ok,
            "github_err": green_gh_err,
            "cwd_has_git": (cwd / ".git").exists(),
            "nearby_tilexr_dirs": local_clones[:20],
        },
        "workers_all_ok": bool(wres.get("all_ok")),
        "workers": workers_summary,
    }
    return _emit_ok(payload) if payload["ok"] else _emit_err(payload)


if __name__ == "__main__":
    raise SystemExit(main())
