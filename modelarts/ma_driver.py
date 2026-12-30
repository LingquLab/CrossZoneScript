#!/usr/bin/env python3
"""Compact CrossZoneScript driver for ModelArts 8-node P2P CLOS URMA+MEM benchmark."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import modelarts_workers as mw

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean(val):
    if isinstance(val, str):
        return CTRL_RE.sub("", val.replace("\r\n", "\n").replace("\r", "\n"))
    if isinstance(val, list):
        return [clean(x) for x in val]
    if isinstance(val, dict):
        return {k: clean(v) for k, v in val.items()}
    return val


def resolve_key(parsed: dict, explicit_key: str | None) -> Path:
    if explicit_key:
        p = Path(explicit_key).expanduser()
        if not p.is_file():
            raise RuntimeError(f"key_file not found: {p}")
        return p
    key_pair = parsed.get("key_pair")
    if not key_pair:
        raise RuntimeError("no key_pair in job text")
    home = Path.home()
    dirs = [home / ".ssh"]
    for sub in ("Downloads", "Desktop", "Documents"):
        d = home / sub
        if d.is_dir():
            dirs.append(d)
    found = mw.find_private_key(key_pair, dirs)
    if found is None:
        raise RuntimeError(f"private key for {key_pair!r} not found in {[str(d) for d in dirs]}")
    return found


def compact_workers(workers: list[dict], max_out: int = 1200) -> list[dict]:
    out = []
    for w in workers:
        item = {
            "name": w.get("name"),
            "ok": w.get("ok"),
            "hostname": w.get("hostname"),
            "ssh_target": w.get("ssh_target"),
            "ssh_port": w.get("ssh_port"),
            "npu_count": w.get("npu_count"),
            "rc": w.get("rc"),
        }
        if w.get("stdout"):
            s = str(w["stdout"])
            item["stdout"] = s[-max_out:] if len(s) > max_out else s
        if w.get("stderr"):
            s = str(w["stderr"])
            item["stderr"] = s[-600:] if len(s) > 600 else s
        if w.get("error"):
            item["error"] = str(w["error"])[:400]
        out.append(item)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--args-file", required=True)
    cli = ap.parse_args()
    args = json.loads(Path(cli.args_file).read_text(encoding="utf-8"))

    action = args.get("action", "probe")
    job_file = SCRIPT_DIR / args.get("job_file", "job_b70ab04f.txt")
    parsed = mw.parse_job_text(job_file.read_text(encoding="utf-8"))
    key_file = resolve_key(parsed, args.get("key_file"))
    port_range = mw.parse_port_range(args.get("port_range", "30000:30200"))
    fallback_end = int(args.get("fallback_port_end", 31000))
    timeout = int(args.get("timeout", 180))
    user = mw.resolve_workspace_user(args.get("user", "d00943142"))
    namespace = args.get("namespace", "tilexr")
    nfs_mount = args.get("nfs_mount")

    if action == "probe":
        conn = mw.run_remote(
            parsed=parsed,
            key_file=key_file,
            port_range=port_range,
            fallback_end=fallback_end,
            exec_cmd=None,
            selected_workers=None,
            timeout=timeout,
        )
        if not conn.get("all_ok"):
            print(json.dumps(clean({
                "ok": False, "stage": "connect",
                "workers": compact_workers(conn.get("workers", [])),
            }), ensure_ascii=False))
            return 1
        ws = mw.init_hybrid_workspace(
            parsed=parsed,
            key_file=key_file,
            port_range=port_range,
            fallback_end=fallback_end,
            workspace_user=user,
            namespace=namespace,
            explicit_nfs_mount=nfs_mount,
            timeout=timeout,
        )
        env_cmd = (
            "echo HOST=$(hostname); "
            "echo IP=$(hostname -I | awk '{print $1}'); "
            "echo NPU_PROCS=$(npu-smi info 2>/dev/null | grep -c 'No running processes' || true); "
            "ls -d /usr/local/Ascend/cann* /usr/local/Ascend/ascend-toolkit/* 2>/dev/null | head -n 6; "
            "echo ROOTINFO=$(ls -la /etc/hccl_rootinfo* 2>/dev/null | tr '\\n' ';'); "
            "echo LIBRA=$(for f in $(find /usr/local/Ascend -name libra.so 2>/dev/null); do "
            "  nm -D \"$f\" 2>/dev/null | grep -q RaCtxQpBind && echo \"$f:OK\" || echo \"$f:NO\"; done | tr '\\n' ';'); "
            "echo EXISTING_TILEXR=$(find /mnt/sfsturbo/tilexr -maxdepth 4 \\( -name libtile-comm.so -o -name CMakeLists.txt \\) 2>/dev/null | head -n 12 | tr '\\n' ';')"
        )
        chk = mw.run_remote(
            parsed=parsed,
            key_file=key_file,
            port_range=port_range,
            fallback_end=fallback_end,
            exec_cmd=env_cmd,
            selected_workers=args.get("workers", ["worker-0", "worker-1"]),
            timeout=timeout,
        )
        out = {
            "ok": bool(ws.get("all_ok") and chk.get("all_ok")),
            "job_id": conn.get("job_id"),
            "worker_count": conn.get("worker_count"),
            "shared_nfs_mounts": conn.get("shared_nfs_mounts"),
            "layout": ws.get("layout"),
            "connect_workers": [
                {"name": w.get("name"), "host": w.get("hostname"), "target": w.get("ssh_target"), "port": w.get("ssh_port"), "npus": w.get("npu_count")}
                for w in conn.get("workers", [])
            ],
            "env_check": compact_workers(chk.get("workers", []), max_out=1600),
        }
        print(json.dumps(clean(out), ensure_ascii=False))
        return 0 if out["ok"] else 1

    if action == "upload_bench":
        src = SCRIPT_DIR.parent / "bench" / "clos_p2p_mix_bench"
        if not src.is_dir():
            raise RuntimeError(f"missing bench dir in snapshot: {src}")
        res = mw.upload_to_cluster(
            parsed=parsed,
            key_file=key_file,
            port_range=port_range,
            fallback_end=fallback_end,
            src_path=src,
            dest_path=args.get("dest"),
            kind="repo",
            workspace_user=user,
            namespace=namespace,
            explicit_nfs_mount=nfs_mount,
            timeout=timeout,
        )
        print(json.dumps(clean({"ok": res.get("ok"), "dest": res.get("dest"), "elapsed_s": res.get("elapsed_s")}), ensure_ascii=False))
        return 0 if res.get("ok") else 1

    if action == "exec_cmd":
        cmd = args.get("cmd")
        if not cmd:
            raise RuntimeError("missing cmd")
        workers = args.get("workers") or ["worker-0"]
        max_out = int(args.get("max_out", 2800))
        res = mw.run_remote(
            parsed=parsed,
            key_file=key_file,
            port_range=port_range,
            fallback_end=fallback_end,
            exec_cmd=cmd,
            selected_workers=workers,
            timeout=timeout,
        )
        out = {
            "ok": bool(res.get("all_ok")),
            "elapsed_s": res.get("elapsed_s"),
            "workers": compact_workers(res.get("workers", []), max_out=max_out),
        }
        print(json.dumps(clean(out), ensure_ascii=False))
        return 0 if out["ok"] else 1

    raise RuntimeError(f"unknown action: {action!r}")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps(clean({"ok": False, "error": f"{type(exc).__name__}: {exc}"}), ensure_ascii=False))
        raise SystemExit(1)
