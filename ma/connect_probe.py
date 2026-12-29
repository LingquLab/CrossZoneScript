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
    if key_file is not None:
        for needle in (str(key_file), str(key_file).replace("\\", "/"), key_file.name):
            if needle:
                text = text.replace(needle, "<key>")
    text = CTRL_RE.sub(" ", text).replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    text = " ".join(text.split())
    return text[:limit]


def _emit(payload: dict, rc: int) -> int:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return rc


def main() -> int:
    parsed = modelarts_workers.parse_job_text(JOB_TEXT)
    try:
        green_user = modelarts_workers.resolve_workspace_user()
    except Exception:
        green_user = "unknown"

    search_dirs: list[Path] = [Path.home() / ".ssh"]
    user_profile = os.environ.get("USERPROFILE")
    if user_profile:
        alt = Path(user_profile) / ".ssh"
        if alt not in search_dirs:
            search_dirs.append(alt)

    key_name = parsed.get("key_pair") or ""
    key_file = modelarts_workers.find_private_key(key_name, search_dirs) if key_name else None
    if key_file is None:
        return _emit(
            {
                "ok": False,
                "error": "private_key_not_found",
                "key_pair": key_name,
                "green_user": green_user,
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
        "worker_count": res.get("worker_count"),
        "queried_count": res.get("queried_count"),
        "elapsed_s": res.get("elapsed_s"),
        "shared_nfs_mounts": res.get("shared_nfs_mounts") or [],
        "workers": workers_out,
    }
    return _emit(payload, 0 if ok else 1)


if __name__ == "__main__":
    raise SystemExit(main())
