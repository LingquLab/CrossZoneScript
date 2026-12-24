#!/usr/bin/env python3
"""Cross-zone Git-session wrapper for modelarts_workers.py."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import modelarts_workers as mw


def _sanitize_result(res: dict) -> dict:
    out = dict(res)
    if out.get("key_file"):
        out["key_file"] = Path(str(out["key_file"])).name
    if isinstance(out.get("entry"), dict) and "url" in out["entry"]:
        out["entry"] = {"url": out["entry"]["url"]}
    return out


def _fail(payload: dict | str) -> int:
    if isinstance(payload, dict):
        text = json.dumps(payload, ensure_ascii=False)
    else:
        text = str(payload)
    if len(text.encode("utf-8")) > 2500:
        text = text[:2000] + "...(truncated)"
    sys.stderr.write(text + "\n")
    return 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    cli_args = parser.parse_args()

    try:
        params = json.loads(Path(cli_args.args_file).read_text(encoding="utf-8"))
        if "parsed" in params and isinstance(params["parsed"], dict):
            parsed = params["parsed"]
        elif "job_text" in params:
            parsed = mw.parse_job_text(params["job_text"])
            if params.get("key_pair") and not parsed.get("key_pair"):
                parsed["key_pair"] = params["key_pair"]
        else:
            return _fail("Missing 'parsed' or 'job_text' in args.")

        if not parsed.get("entry"):
            return _fail("Missing ssh:// entry URL.")

        explicit_key = Path(params["key_file"]) if params.get("key_file") else None
        extra_dirs = [Path(d) for d in params.get("key_dirs", [])] if params.get("key_dirs") else None
        key_file = mw.resolve_key_file(parsed, explicit_key, extra_dirs)
        port_range = mw.parse_port_range(params.get("port_range", "30000:30200"))
        fallback_end = int(params.get("fallback_port_end", 31000))
        timeout = int(params.get("timeout", 120))
        action = params.get("action", "connect")
        selected = params.get("workers") or None

        if action == "connect":
            res = mw.run_remote(
                parsed=parsed,
                key_file=key_file,
                port_range=port_range,
                fallback_end=fallback_end,
                exec_cmd=None,
                selected_workers=selected,
                timeout=timeout,
            )
            clean = _sanitize_result(res)
            if clean.get("all_ok"):
                print(json.dumps(clean, ensure_ascii=False))
                return 0
            failed = [w for w in clean.get("workers", []) if not w.get("ok")]
            passed = [w["name"] for w in clean.get("workers", []) if w.get("ok")]
            return _fail({
                "all_ok": False,
                "job_id": clean.get("job_id"),
                "ma_job_name": clean.get("ma_job_name"),
                "key_file": clean.get("key_file"),
                "worker_count": clean.get("worker_count"),
                "passed_count": len(passed),
                "failed_count": len(failed),
                "shared_nfs_mounts": clean.get("shared_nfs_mounts"),
                "failed_workers": failed[:16],
            })

        if action == "exec":
            cmd = params.get("cmd")
            if not cmd:
                return _fail("Missing 'cmd' for exec action.")
            res = mw.run_remote(
                parsed=parsed,
                key_file=key_file,
                port_range=port_range,
                fallback_end=fallback_end,
                exec_cmd=cmd,
                selected_workers=selected,
                timeout=timeout,
            )
            clean = _sanitize_result(res)
            if clean.get("all_ok"):
                print(json.dumps(clean, ensure_ascii=False))
                return 0
            failed = [w for w in clean.get("workers", []) if not w.get("ok")]
            return _fail({
                "all_ok": False,
                "passed_count": sum(1 for w in clean.get("workers", []) if w.get("ok")),
                "failed_workers": failed[:8],
            })

        if action == "init-workspace":
            ws_user = mw.resolve_workspace_user(params.get("user"))
            res = mw.init_hybrid_workspace(
                parsed=parsed,
                key_file=key_file,
                port_range=port_range,
                fallback_end=fallback_end,
                workspace_user=ws_user,
                namespace=params.get("namespace", "tilexr"),
                explicit_nfs_mount=params.get("nfs_mount"),
                timeout=timeout,
            )
            if res.get("all_ok"):
                print(json.dumps(res, ensure_ascii=False))
                return 0
            return _fail(res)

        return _fail(f"Unsupported action: {action}")
    except SystemExit as exc:
        return _fail(str(exc))
    except Exception as exc:
        return _fail(f"{type(exc).__name__}: {exc}")


if __name__ == "__main__":
    raise SystemExit(main())
