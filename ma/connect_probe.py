#!/usr/bin/env python3
"""Read-only 16-worker ModelArts SSH discovery and NPU/NFS probe."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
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


def _clean_text(value: object, limit: int = 160, key_file: Path | None = None) -> str:
    text = str(value or "")
    scrub_targets: list[str] = [str(EXTRA_KEY_DIR), str(EXTRA_KEY_DIR).replace("\\", "/")]
    if key_file is not None:
        scrub_targets.extend([str(key_file), str(key_file).replace("\\", "/"), key_file.name])
    for needle in scrub_targets:
        if needle:
            text = text.replace(needle, "<key>")
    text = CTRL_RE.sub(" ", text).replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    text = " ".join(text.split())
    return text[:limit]


def _compact_failure(payload: dict) -> str:
    workers = payload.get("workers")
    if isinstance(workers, list):
        ok_workers = [w for w in workers if w.get("ok")]
        failed = [
            {
                "name": w.get("name"),
                "ip": w.get("ip"),
                "ssh_target": w.get("ssh_target"),
                "ssh_port": w.get("ssh_port"),
                "discovery": w.get("discovery"),
                "error": w.get("error", ""),
            }
            for w in workers
            if not w.get("ok")
        ]
        summary: dict = {
            "ok": False,
            "job_id": payload.get("job_id"),
            "green_user": payload.get("green_user"),
            "key_found": payload.get("key_found"),
            "ssh_bin_found": payload.get("ssh_bin_found"),
            "worker_count": payload.get("worker_count"),
            "ok_count": len(ok_workers),
            "shared_nfs_mounts": payload.get("shared_nfs_mounts") or [],
            "failed_workers": failed[:16],
            "sample_ok_workers": ok_workers[:2],
        }
    else:
        summary = dict(payload)

    encoded = json.dumps(summary, ensure_ascii=False, separators=(",", ":"))
    if len(encoded.encode("utf-8")) <= 2400:
        return encoded
    if isinstance(summary.get("failed_workers"), list):
        for w in summary["failed_workers"]:
            if isinstance(w.get("error"), str):
                w["error"] = w["error"][:80]
        encoded = json.dumps(summary, ensure_ascii=False, separators=(",", ":"))
        while len(encoded.encode("utf-8")) > 2400 and len(summary["failed_workers"]) > 1:
            summary["failed_workers"].pop()
            summary["failed_truncated"] = True
            encoded = json.dumps(summary, ensure_ascii=False, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > 2400:
        encoded = encoded.encode("utf-8")[:2400].decode("utf-8", errors="ignore")
    return encoded


def _emit(payload: dict, rc: int) -> int:
    if rc == 0:
        sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    else:
        sys.stderr.write(_compact_failure(payload) + "\n")
        sys.stderr.flush()
    return rc


def _find_key_in_extra_dir(extra_dir: Path) -> tuple[Path | None, bool, int]:
    if not extra_dir.is_dir():
        return None, False, 0
    files = [
        item for item in sorted(extra_dir.iterdir())
        if item.is_file() and not item.name.lower().endswith(".pub")
    ]
    pem_files = [item for item in files if item.name.lower().endswith(".pem")]
    for item in files:
        lname = item.name.lower()
        if "huabei3" in lname and "fp8" in lname:
            return item, True, len(pem_files)
    for item in files:
        if "huabei3" in item.name.lower():
            return item, True, len(pem_files)
    if len(pem_files) == 1:
        return pem_files[0], True, 1
    return None, True, len(pem_files)


def main() -> int:
    parsed = modelarts_workers.parse_job_text(JOB_TEXT)
    try:
        green_user = modelarts_workers.resolve_workspace_user()
    except Exception:
        green_user = "unknown"

    ssh_bin_found = bool(modelarts_workers.find_openssh_tool("ssh"))
    search_dirs: list[Path] = [EXTRA_KEY_DIR, Path.home() / ".ssh"]
    user_profile = os.environ.get("USERPROFILE")
    if user_profile:
        alt = Path(user_profile) / ".ssh"
        if alt not in search_dirs:
            search_dirs.append(alt)

    key_name = parsed.get("key_pair") or ""
    key_file = modelarts_workers.find_private_key(key_name, search_dirs) if key_name else None
    extra_dir_exists = EXTRA_KEY_DIR.is_dir()
    pem_count = 0
    if key_file is None:
        key_file, extra_dir_exists, pem_count = _find_key_in_extra_dir(EXTRA_KEY_DIR)
    if key_file is None:
        return _emit(
            {
                "ok": False,
                "error": "private_key_not_found",
                "key_pair": key_name,
                "green_user": green_user,
                "key_found": False,
                "ssh_bin_found": ssh_bin_found,
                "extra_dir_exists": extra_dir_exists,
                "pem_count": pem_count,
            },
            1,
        )

    try:
        res = modelarts_workers.run_remote(
            parsed=parsed,
            key_file=key_file,
            port_range=(30000, 30200),
            fallback_end=31000,
            exec_cmd=None,
            selected_workers=None,
            timeout=120,
        )
    except Exception as exc:
        return _emit(
            {
                "ok": False,
                "job_id": parsed.get("job_id"),
                "green_user": green_user,
                "key_found": True,
                "ssh_bin_found": ssh_bin_found,
                "error": f"{type(exc).__name__}: {_clean_text(exc, 300, key_file)}",
            },
            1,
        )

    workers_out = []
    for w in res.get("workers") or []:
        entry: dict = {
            "name": w.get("name"),
            "ip": w.get("ip"),
            "ssh_target": w.get("ssh_target"),
            "ssh_port": w.get("ssh_port"),
            "discovery": w.get("discovery"),
            "ok": bool(w.get("ok")),
            "hostname": w.get("hostname"),
            "npu_count": w.get("npu_count"),
        }
        err = _clean_text(w.get("error"), 160, key_file)
        if err:
            entry["error"] = err
        workers_out.append(entry)

    ok = bool(res.get("all_ok"))
    payload = {
        "ok": ok,
        "job_id": res.get("job_id"),
        "ma_job_name": res.get("ma_job_name"),
        "ma_job_start_time": res.get("ma_job_start_time"),
        "green_user": green_user,
        "key_found": True,
        "ssh_bin_found": ssh_bin_found,
        "worker_count": res.get("worker_count"),
        "queried_count": res.get("queried_count"),
        "elapsed_s": res.get("elapsed_s"),
        "shared_nfs_mounts": res.get("shared_nfs_mounts") or [],
        "workers": workers_out,
    }
    return _emit(payload, 0 if ok else 1)


if __name__ == "__main__":
    raise SystemExit(main())
