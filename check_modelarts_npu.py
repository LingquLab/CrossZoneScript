#!/usr/bin/env python3
"""Connect to ModelArts workers via modelarts_workers.py and check NPU status."""

from __future__ import annotations

import json
from pathlib import Path
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import modelarts_workers  # noqa: E402

PARSED = {
    "job_id": "4a055577-8d4d-4c2e-a34c-d063605b2f9b",
    "entry": {
        "url": "ssh://root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com:31139",
        "user": "root",
        "host": "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com",
        "port": 31139,
    },
    "key_pair": "public_huabei3_fp8",
    "working_dir": "/home/ma-user/modelarts/user-job-dir",
    "declared_instance_count": 8,
    "worker_count": 8,
    "workers": [
        {"name": "worker-0", "index": 0, "ip": "10.129.106.45"},
        {"name": "worker-1", "index": 1, "ip": "10.129.107.64"},
        {"name": "worker-2", "index": 2, "ip": "10.129.107.153"},
        {"name": "worker-3", "index": 3, "ip": "10.129.108.218"},
        {"name": "worker-4", "index": 4, "ip": "10.129.105.119"},
        {"name": "worker-5", "index": 5, "ip": "10.129.105.85"},
        {"name": "worker-6", "index": 6, "ip": "10.129.105.57"},
        {"name": "worker-7", "index": 7, "ip": "10.129.110.246"},
    ],
    "warnings": [],
}


def sanitize_text(text: str | None, limit: int = 5500) -> str:
    if not text:
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = "".join(ch for ch in text if ch in ("\n", "\t") or ord(ch) >= 0x20)
    if len(cleaned) > limit:
        cleaned = cleaned[:limit] + "\n...[truncated]"
    return cleaned


def locate_key(key_pair: str) -> tuple[Path | None, list[str]]:
    home = Path.home()
    candidates = [
        ("~/.ssh", home / ".ssh"),
        ("~/Desktop", home / "Desktop"),
        ("~/Downloads", home / "Downloads"),
        ("~/Documents", home / "Documents"),
    ]
    dirs: list[Path] = []
    searched: list[str] = []
    for label, path in candidates:
        if path.is_dir():
            dirs.append(path)
            searched.append(label)
    found = modelarts_workers.find_private_key(key_pair, dirs)
    return found, searched


def fail_json(payload: dict) -> int:
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    encoded = text.encode("utf-8")
    if len(encoded) > 2700:
        text = encoded[:2650].decode("utf-8", errors="ignore") + "...[truncated]"
    sys.stderr.write(text + "\n")
    return 1


def main() -> int:
    key_file, searched = locate_key(PARSED["key_pair"])
    if key_file is None:
        return fail_json({
            "stage": "locate_key",
            "job_id": PARSED["job_id"],
            "key_pair": PARSED["key_pair"],
            "searched": searched,
            "error": "Matching private key not found",
        })

    port_range = (30000, 30200)
    fallback_end = 31000

    try:
        connect_res = modelarts_workers.run_remote(
            parsed=PARSED,
            key_file=key_file,
            port_range=port_range,
            fallback_end=fallback_end,
            exec_cmd=None,
            selected_workers=None,
            timeout=75,
        )
    except Exception as exc:
        return fail_json({
            "stage": "connect",
            "job_id": PARSED["job_id"],
            "entry_url": PARSED["entry"]["url"],
            "key_name": key_file.name,
            "error": sanitize_text(f"{type(exc).__name__}: {exc}", 1500),
        })

    ok_names = [w["name"] for w in connect_res.get("workers", []) if w.get("ok")]
    npu_by_name: dict[str, dict] = {}
    npu_exec_error: str | None = None

    if ok_names:
        try:
            npu_res = modelarts_workers.run_remote(
                parsed=PARSED,
                key_file=key_file,
                port_range=port_range,
                fallback_end=fallback_end,
                exec_cmd="timeout 20 npu-smi info 2>&1",
                selected_workers=ok_names,
                timeout=90,
            )
            for item in npu_res.get("workers", []):
                npu_by_name[item["name"]] = item
        except Exception as exc:
            npu_exec_error = sanitize_text(f"{type(exc).__name__}: {exc}", 600)

    merged_workers = []
    npu_all_ok = bool(connect_res.get("all_ok")) and npu_exec_error is None
    for w in connect_res.get("workers", []):
        name = w["name"]
        entry = {
            "name": name,
            "ip": w.get("ip"),
            "ssh_target": w.get("ssh_target"),
            "ssh_port": w.get("ssh_port"),
            "discovery": w.get("discovery"),
            "connect_ok": bool(w.get("ok")),
            "hostname": w.get("hostname"),
            "mgmt_cidr": w.get("mgmt_cidr"),
            "npu_count": w.get("npu_count"),
        }
        if not w.get("ok"):
            entry["connect_error"] = sanitize_text(w.get("error"), 200)
            npu_all_ok = False
        else:
            npu_item = npu_by_name.get(name)
            if npu_item is None:
                entry["npu_ok"] = False
                entry["npu_error"] = npu_exec_error or "missing npu-smi result"
                npu_all_ok = False
            else:
                entry["npu_ok"] = bool(npu_item.get("ok"))
                entry["npu_exit_code"] = npu_item.get("exit_code")
                entry["npu_smi"] = sanitize_text(npu_item.get("stdout"), 5500)
                if not npu_item.get("ok"):
                    entry["npu_error"] = sanitize_text(npu_item.get("stderr") or npu_item.get("error"), 300)
                    npu_all_ok = False
        merged_workers.append(entry)

    payload = {
        "job_id": connect_res.get("job_id"),
        "ma_job_name": connect_res.get("ma_job_name"),
        "key_name": key_file.name,
        "worker_count": connect_res.get("worker_count"),
        "queried_count": connect_res.get("queried_count"),
        "connect_all_ok": bool(connect_res.get("all_ok")),
        "npu_all_ok": npu_all_ok,
        "shared_nfs_mounts": connect_res.get("shared_nfs_mounts"),
        "connect_elapsed_s": connect_res.get("elapsed_s"),
        "workers": merged_workers,
    }

    if payload["connect_all_ok"] and payload["npu_all_ok"]:
        out = json.dumps(payload, ensure_ascii=False, indent=2)
        if len(out.encode("utf-8")) > 60000:
            for w in payload["workers"]:
                if "npu_smi" in w:
                    w["npu_smi"] = sanitize_text(w["npu_smi"], 3000)
            out = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        sys.stdout.write(out + "\n")
        return 0

    compact = {
        "stage": "partial_or_failed",
        "job_id": payload["job_id"],
        "ma_job_name": payload["ma_job_name"],
        "key_name": payload["key_name"],
        "connect_all_ok": payload["connect_all_ok"],
        "npu_all_ok": payload["npu_all_ok"],
        "npu_exec_error": npu_exec_error,
        "shared_nfs_mounts": [m.get("mountpoint") for m in (payload.get("shared_nfs_mounts") or []) if m.get("writable")],
        "workers": [
            {
                "name": w["name"],
                "ssh": f"{w.get('ssh_target')}:{w.get('ssh_port')}" if w.get("ssh_port") else w.get("ip"),
                "c_ok": w["connect_ok"],
                "host": w.get("hostname"),
                "npu": w.get("npu_count"),
                "c_err": w.get("connect_error"),
                "n_ok": w.get("npu_ok"),
                "n_rc": w.get("npu_exit_code"),
                "n_err": w.get("npu_error"),
            }
            for w in merged_workers
        ],
    }
    return fail_json(compact)


if __name__ == "__main__":
    raise SystemExit(main())
