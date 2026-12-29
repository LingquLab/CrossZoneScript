#!/usr/bin/env python3
"""Cross-zone runner wrapper for modelarts_workers.py."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import modelarts_workers as mw


def sanitize_connect(res: dict) -> dict:
    workers = []
    for w in res.get("workers", []):
        item = {
            "name": w.get("name"),
            "ip": w.get("ip"),
            "ssh_target": w.get("ssh_target"),
            "ssh_port": w.get("ssh_port"),
            "alias": w.get("alias"),
            "discovery": w.get("discovery"),
            "ok": bool(w.get("ok")),
        }
        if item["ok"]:
            item["hostname"] = w.get("hostname")
            item["mgmt_cidr"] = w.get("mgmt_cidr")
            item["npu_count"] = w.get("npu_count")
        else:
            item["exit_code"] = w.get("exit_code")
            item["error"] = (w.get("error") or "")[:200]
        workers.append(item)
    return {
        "job_id": res.get("job_id"),
        "ma_job_name": res.get("ma_job_name"),
        "worker_count": res.get("worker_count"),
        "queried_count": res.get("queried_count"),
        "all_ok": bool(res.get("all_ok")),
        "elapsed_s": res.get("elapsed_s"),
        "key_basename": Path(res["key_file"]).name if res.get("key_file") else None,
        "shared_nfs_mounts": res.get("shared_nfs_mounts", []),
        "workers": workers,
    }


def sanitize_exec(res: dict) -> dict:
    workers = []
    for w in res.get("workers", []):
        workers.append({
            "name": w.get("name"),
            "ssh_target": w.get("ssh_target"),
            "ssh_port": w.get("ssh_port"),
            "ok": bool(w.get("ok")),
            "exit_code": w.get("exit_code"),
            "stdout": w.get("stdout", ""),
            "stderr": w.get("stderr", ""),
        })
    return {
        "job_id": res.get("job_id"),
        "worker_count": res.get("worker_count"),
        "queried_count": res.get("queried_count"),
        "all_ok": bool(res.get("all_ok")),
        "elapsed_s": res.get("elapsed_s"),
        "workers": workers,
    }


def fail_stderr(payload) -> int:
    text = json.dumps(payload, ensure_ascii=False) if not isinstance(payload, str) else payload
    if len(text) > 2800:
        text = text[:2780] + "...[truncated]"
    sys.stderr.write(text + "\n")
    return 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    cli = parser.parse_args()
    args = json.loads(Path(cli.args_file).read_text(encoding="utf-8"))

    cmd = args.get("command", "connect")
    parsed = args.get("parsed")
    if parsed is None:
        parsed = mw.parse_job_text(args.get("job_text", ""))
    if not parsed.get("entry"):
        return fail_stderr("Missing ssh:// entry URL in job input.")

    explicit_key = Path(args["key_file"]) if args.get("key_file") else None
    extra_dirs = [Path(d) for d in (args.get("key_dir") or [])]
    try:
        key_file = mw.resolve_key_file(parsed, explicit_key, extra_dirs)
    except SystemExit as exc:
        return fail_stderr(str(exc))

    port_range = mw.parse_port_range(args.get("port_range", "30000:30200"))
    fallback_end = int(args.get("fallback_port_end", 31000))
    timeout = int(args.get("timeout", 90))

    try:
        if cmd in ("connect", "exec"):
            selected = args.get("workers") or None
            exec_cmd = args.get("cmd") if cmd == "exec" else None
            if cmd == "exec" and not exec_cmd:
                return fail_stderr("Missing cmd for exec")
            res = mw.run_remote(
                parsed=parsed,
                key_file=key_file,
                port_range=port_range,
                fallback_end=fallback_end,
                exec_cmd=exec_cmd,
                selected_workers=selected,
                timeout=timeout,
            )
            out = sanitize_connect(res) if cmd == "connect" else sanitize_exec(res)
            if out["all_ok"]:
                print(json.dumps(out, ensure_ascii=False))
                return 0
            return fail_stderr(out)

        if cmd == "init-workspace":
            user = mw.resolve_workspace_user(args.get("user"))
            res = mw.init_hybrid_workspace(
                parsed=parsed,
                key_file=key_file,
                port_range=port_range,
                fallback_end=fallback_end,
                workspace_user=user,
                namespace=args.get("namespace", "tilexr"),
                explicit_nfs_mount=args.get("nfs_mount"),
                timeout=timeout,
            )
            if res.get("all_ok"):
                print(json.dumps(res, ensure_ascii=False))
                return 0
            return fail_stderr(res)

        if cmd == "upload":
            user = mw.resolve_workspace_user(args.get("user"))
            res = mw.upload_to_cluster(
                parsed=parsed,
                key_file=key_file,
                port_range=port_range,
                fallback_end=fallback_end,
                src_path=Path(args["src"]),
                dest_path=args.get("dest"),
                kind=args.get("kind", "auto"),
                workspace_user=user,
                namespace=args.get("namespace", "tilexr"),
                explicit_nfs_mount=args.get("nfs_mount"),
                timeout=timeout,
            )
            if res.get("ok"):
                print(json.dumps(res, ensure_ascii=False))
                return 0
            return fail_stderr(res)

        return fail_stderr(f"Unsupported command: {cmd}")
    except Exception as exc:
        return fail_stderr(f"{type(exc).__name__}: {exc}")


if __name__ == "__main__":
    raise SystemExit(main())
