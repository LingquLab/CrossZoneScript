#!/usr/bin/env python3
"""Generic cross-zone EXEC wrapper for modelarts_workers.py."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
import warnings

CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
MAX_STDERR_BYTES = 2500
MAX_FIELD_CHARS = 2000


def _clean_str(value: object, max_chars: int | None = None) -> str:
    text = str(value).replace("\r\n", "\n").replace("\r", "\n")
    text = CONTROL_CHARS_RE.sub("?", text)
    if max_chars is not None and len(text) > max_chars:
        text = text[:max_chars] + "...[truncated]"
    return text


def _clean_obj(value: object) -> object:
    if isinstance(value, str):
        return _clean_str(value)
    if isinstance(value, list):
        return [_clean_obj(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _clean_obj(v) for k, v in value.items()}
    return value


def _dump_json(payload: dict) -> str:
    return json.dumps(_clean_obj(payload), ensure_ascii=False, separators=(",", ":"))


def _emit_error(payload: dict) -> int:
    text = _dump_json(payload)
    encoded = text.encode("utf-8")
    if len(encoded) > MAX_STDERR_BYTES:
        fallback = {
            "ok": False,
            "error": _clean_str(payload.get("error") or "operation failed", 800),
            "error_type": _clean_str(payload.get("error_type") or "Error", 80),
            "truncated": True,
        }
        text = _dump_json(fallback)
    sys.stderr.write(text + "\n")
    sys.stderr.flush()
    return 1


def _emit_ok(payload: dict) -> int:
    sys.stdout.write(_dump_json(payload) + "\n")
    sys.stdout.flush()
    return 0


def _sanitize_entry(entry: object) -> dict | None:
    if not isinstance(entry, dict):
        return None
    return {
        "url": entry.get("url"),
        "user": entry.get("user"),
        "host": entry.get("host"),
        "port": entry.get("port"),
    }


def _sanitize_worker(worker: dict, include_output: bool) -> dict:
    item = {
        "name": worker.get("name"),
        "ip": worker.get("ip"),
        "ssh_target": worker.get("ssh_target"),
        "ssh_port": worker.get("ssh_port"),
        "alias": worker.get("alias"),
        "discovery": worker.get("discovery"),
        "ok": bool(worker.get("ok")),
        "hostname": worker.get("hostname"),
        "mgmt_cidr": worker.get("mgmt_cidr"),
        "npu_count": worker.get("npu_count"),
        "exit_code": worker.get("exit_code"),
        "error": _clean_str(worker["error"], 400) if worker.get("error") else None,
    }
    if include_output:
        if worker.get("stdout") is not None:
            item["stdout"] = _clean_str(worker["stdout"], MAX_FIELD_CHARS)
        if worker.get("stderr") is not None:
            item["stderr"] = _clean_str(worker["stderr"], MAX_FIELD_CHARS)
    return item


def _sanitize_connect_result(res: dict, parsed: dict, key_file: Path, action: str) -> dict:
    include_output = action == "exec"
    workers = [_sanitize_worker(w, include_output) for w in (res.get("workers") or [])]
    nfs_mounts = []
    for m in res.get("shared_nfs_mounts") or []:
        if isinstance(m, dict):
            nfs_mounts.append(
                {
                    "mountpoint": m.get("mountpoint"),
                    "fstype": m.get("fstype"),
                    "size": m.get("size"),
                    "avail": m.get("avail"),
                    "writable": bool(m.get("writable")),
                }
            )
    return {
        "job_id": res.get("job_id") or parsed.get("job_id"),
        "ma_job_name": res.get("ma_job_name"),
        "ma_job_start_time": res.get("ma_job_start_time"),
        "entry": _sanitize_entry(res.get("entry") or parsed.get("entry")),
        "key_pair": parsed.get("key_pair"),
        "key_matched": True,
        "key_name": key_file.name,
        "declared_instance_count": parsed.get("declared_instance_count"),
        "pasted_workers_count": len(parsed.get("workers") or []),
        "worker_count": res.get("worker_count"),
        "queried_count": res.get("queried_count"),
        "all_ok": bool(res.get("all_ok")),
        "elapsed_s": res.get("elapsed_s"),
        "warnings": list(parsed.get("warnings") or []),
        "shared_nfs_mounts": nfs_mounts,
        "workers": workers,
    }


def _parse_selected_workers(value: object) -> list[str] | None:
    if value is None:
        return None
    if isinstance(value, str):
        items = [w.strip() for w in value.split(",") if w.strip()]
        return items or None
    if isinstance(value, list):
        items = [str(w).strip() for w in value if str(w).strip()]
        return items or None
    raise ValueError("workers must be a list or comma-separated string")


def _summarize_failure(sanitized: dict) -> dict:
    failed = [
        {
            "name": w.get("name"),
            "ip": w.get("ip"),
            "ssh_target": w.get("ssh_target"),
            "ssh_port": w.get("ssh_port"),
            "exit_code": w.get("exit_code"),
            "error": w.get("error"),
        }
        for w in (sanitized.get("workers") or [])
        if not w.get("ok")
    ]
    return {
        "ok": False,
        "error": "One or more workers failed verification" if failed else "No workers discovered",
        "job_id": sanitized.get("job_id"),
        "ma_job_name": sanitized.get("ma_job_name"),
        "entry": sanitized.get("entry"),
        "key_name": sanitized.get("key_name"),
        "declared_instance_count": sanitized.get("declared_instance_count"),
        "worker_count": sanitized.get("worker_count"),
        "queried_count": sanitized.get("queried_count"),
        "ok_count": sum(1 for w in (sanitized.get("workers") or []) if w.get("ok")),
        "failed_count": len(failed),
        "failed_workers": failed[:16],
    }


def _run(args: dict) -> int:
    warnings.simplefilter("ignore")
    script_dir = str(Path(__file__).resolve().parent)
    if script_dir not in sys.path:
        sys.path.insert(0, script_dir)
    import modelarts_workers as mw

    action = str(args.get("action") or "connect").strip()
    job_text = args.get("job_text")
    if not isinstance(job_text, str) or not job_text.strip():
        return _emit_error({"ok": False, "error": "Missing non-empty job_text in args"})

    parsed = mw.parse_job_text(job_text)
    if action == "parse":
        return _emit_ok(parsed)

    if not parsed.get("entry"):
        return _emit_error({"ok": False, "error": "No ssh:// entry URL found in job_text"})

    explicit_key = Path(str(args["key_file"])) if args.get("key_file") else None
    extra_dirs = [Path.home(), Path.home() / ".ssh"]
    for d in args.get("extra_key_dirs") or []:
        if isinstance(d, str) and d.strip():
            extra_dirs.append(Path(d.strip()))

    key_file = mw.resolve_key_file(parsed, explicit_key, extra_dirs)
    port_range = mw.parse_port_range(str(args.get("port_range") or "30000:30200"))
    fallback_end = int(args.get("fallback_port_end") or 31000)
    timeout = int(args.get("timeout") or 90)
    discover_all = bool(args.get("discover_all", True))

    declared = parsed.get("declared_instance_count")
    pasted_workers = parsed.get("workers") or []
    should_discover_all = discover_all and declared is not None and len(pasted_workers) < int(declared)

    if action in ("connect", "exec"):
        selected = _parse_selected_workers(args.get("workers"))
        exec_cmd = str(args["cmd"]) if action == "exec" else None
        if action == "exec" and (not args.get("cmd") or not str(args.get("cmd")).strip()):
            return _emit_error({"ok": False, "error": "Missing non-empty cmd for exec action"})

        if should_discover_all:
            res = mw.run_remote(
                {**parsed, "workers": []},
                key_file=key_file,
                port_range=port_range,
                fallback_end=fallback_end,
                exec_cmd=exec_cmd,
                selected_workers=selected,
                timeout=timeout,
            )
            if len(res.get("workers") or []) < len(pasted_workers):
                res = mw.run_remote(
                    parsed,
                    key_file=key_file,
                    port_range=port_range,
                    fallback_end=fallback_end,
                    exec_cmd=exec_cmd,
                    selected_workers=selected,
                    timeout=timeout,
                )
        else:
            res = mw.run_remote(
                parsed,
                key_file=key_file,
                port_range=port_range,
                fallback_end=fallback_end,
                exec_cmd=exec_cmd,
                selected_workers=selected,
                timeout=timeout,
            )

        sanitized = _sanitize_connect_result(res, parsed, key_file, action)
        if sanitized["all_ok"] and len(sanitized["workers"]) > 0:
            return _emit_ok(sanitized)
        return _emit_error(_summarize_failure(sanitized))

    if action == "init-workspace":
        workspace_user = mw.resolve_workspace_user(args.get("user"))
        namespace = str(args.get("namespace") or "tilexr")
        explicit_nfs = str(args["nfs_mount"]) if args.get("nfs_mount") else None
        target_parsed = {**parsed, "workers": []} if should_discover_all else parsed
        ws_res = mw.init_hybrid_workspace(
            parsed=target_parsed,
            key_file=key_file,
            port_range=port_range,
            fallback_end=fallback_end,
            workspace_user=workspace_user,
            namespace=namespace,
            explicit_nfs_mount=explicit_nfs,
            timeout=timeout,
        )
        if ws_res.get("all_ok"):
            return _emit_ok(ws_res)
        return _emit_error({"ok": False, "error": "init-workspace failed on one or more workers", "result": ws_res})

    return _emit_error({"ok": False, "error": f"Unsupported action: {action}"})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--args-file", required=True, type=Path, help="Path to JSON args file")
    ns = parser.parse_args(argv)
    try:
        args = json.loads(ns.args_file.read_text(encoding="utf-8-sig"))
        if not isinstance(args, dict):
            return _emit_error({"ok": False, "error": "args file must contain a JSON object"})
        return _run(args)
    except SystemExit as exc:
        code = exc.code
        if code in (0, None):
            return 0
        return _emit_error({"ok": False, "error_type": "SystemExit", "error": _clean_str(code, 800)})
    except Exception as exc:
        return _emit_error({"ok": False, "error_type": type(exc).__name__, "error": _clean_str(exc, 1200)})


if __name__ == "__main__":
    raise SystemExit(main())
