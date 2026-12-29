#!/usr/bin/env python3
"""Cross-zone runner for modelarts_workers.py via --args-file."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import modelarts_workers as mw


CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean_str(val):
    if isinstance(val, str):
        return CTRL_RE.sub("", val.replace("\r\n", "\n").replace("\r", "\n"))
    if isinstance(val, list):
        return [clean_str(x) for x in val]
    if isinstance(val, dict):
        return {k: clean_str(v) for k, v in val.items()}
    return val


def resolve_key(parsed: dict, explicit_key: str | None, extra_dirs: list[str] | None) -> Path:
    if explicit_key:
        p = Path(explicit_key).expanduser()
        if not p.is_file():
            raise RuntimeError(f"Explicit key_file not found: {p}")
        return p
    key_pair = parsed.get("key_pair")
    if not key_pair:
        raise RuntimeError("No key_pair found in job_text and no key_file provided.")
    home = Path.home()
    dirs = [home / ".ssh"]
    for d in (extra_dirs or []):
        dirs.append(Path(d).expanduser())
    for fallback_sub in ("Downloads", "Desktop", "Documents"):
        cand = home / fallback_sub
        if cand.is_dir() and cand not in dirs:
            dirs.append(cand)
    found = mw.find_private_key(key_pair, dirs)
    if found is not None:
        return found
    ssh_dir = home / ".ssh"
    ssh_files = sorted(p.name for p in ssh_dir.iterdir() if p.is_file())[:30] if ssh_dir.is_dir() else []
    raise RuntimeError(
        f"Private key matching {key_pair!r} not found in {[str(d) for d in dirs]}; "
        f"~/.ssh entries={ssh_files}"
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--args-file", required=True)
    cli_args = ap.parse_args()

    args = json.loads(Path(cli_args.args_file).read_text(encoding="utf-8"))
    command = args.get("command", "connect")
    job_text = args.get("job_text", "")
    parsed = mw.parse_job_text(job_text)

    if command == "parse":
        print(json.dumps(clean_str(parsed), ensure_ascii=False))
        return 0

    if not parsed.get("entry"):
        print("No ssh:// entry URL found in job_text.", file=sys.stderr)
        return 2

    try:
        key_file = resolve_key(parsed, args.get("key_file"), args.get("key_dirs"))
        port_range = mw.parse_port_range(args.get("port_range", "30000:30200"))
        fallback_end = int(args.get("fallback_port_end", 31000))
        timeout = int(args.get("timeout", 120))

        if command in ("connect", "exec"):
            selected = args.get("workers") or None
            exec_cmd = args.get("cmd") if command == "exec" else None
            if command == "exec" and not exec_cmd:
                raise RuntimeError("Missing 'cmd' for exec command.")
            result = mw.run_remote(
                parsed=parsed,
                key_file=key_file,
                port_range=port_range,
                fallback_end=fallback_end,
                exec_cmd=exec_cmd,
                selected_workers=selected,
                timeout=timeout,
            )
            result["key_name"] = key_file.name
            result.pop("key_file", None)
            result = clean_str(result)
            if result.get("all_ok"):
                print(json.dumps(result, ensure_ascii=False))
                return 0
            # Keep stderr compact (<= 2500 bytes) for direct-mode failure reporting
            ok_workers = [w["name"] for w in result.get("workers", []) if w.get("ok")]
            failed_workers = [w for w in result.get("workers", []) if not w.get("ok")]
            err_summary = {
                "job_id": result.get("job_id"),
                "worker_count": result.get("worker_count"),
                "ok_count": len(ok_workers),
                "ok_workers": ok_workers,
                "failed_workers": failed_workers[:16],
                "shared_nfs_mounts": result.get("shared_nfs_mounts"),
                "elapsed_s": result.get("elapsed_s"),
            }
            print(json.dumps(err_summary, ensure_ascii=False)[:2600], file=sys.stderr)
            return 1

        workspace_user = mw.resolve_workspace_user(args.get("user"))
        namespace = args.get("namespace", "tilexr")
        nfs_mount = args.get("nfs_mount")

        if command == "init-workspace":
            res = mw.init_hybrid_workspace(
                parsed=parsed,
                key_file=key_file,
                port_range=port_range,
                fallback_end=fallback_end,
                workspace_user=workspace_user,
                namespace=namespace,
                explicit_nfs_mount=nfs_mount,
                timeout=timeout,
            )
            res = clean_str(res)
            if res.get("all_ok"):
                print(json.dumps(res, ensure_ascii=False))
                return 0
            print(json.dumps(res, ensure_ascii=False)[:2600], file=sys.stderr)
            return 1

        if command == "upload":
            src = args.get("src")
            if not src:
                raise RuntimeError("Missing 'src' for upload command.")
            res = mw.upload_to_cluster(
                parsed=parsed,
                key_file=key_file,
                port_range=port_range,
                fallback_end=fallback_end,
                src_path=Path(src).expanduser(),
                dest_path=args.get("dest"),
                kind=args.get("kind", "auto"),
                workspace_user=workspace_user,
                namespace=namespace,
                explicit_nfs_mount=nfs_mount,
                timeout=int(args.get("timeout", 600)),
            )
            res = clean_str(res)
            if res.get("ok"):
                print(json.dumps(res, ensure_ascii=False))
                return 0
            print(json.dumps(res, ensure_ascii=False)[:2600], file=sys.stderr)
            return 1

        raise RuntimeError(f"Unsupported command: {command!r}")
    except Exception as exc:
        print(clean_str(f"{type(exc).__name__}: {exc}")[:2600], file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
