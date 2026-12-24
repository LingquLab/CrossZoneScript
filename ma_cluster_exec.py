#!/usr/bin/env python3
"""Reusable ModelArts cluster command runner over green SSH."""

from __future__ import annotations

import argparse
import base64
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import time

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import modelarts_workers  # noqa: E402


def sanitize(text: str | bytes | None, limit: int = 12000) -> str:
    if text is None:
        return ""
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = "".join(ch for ch in text if ch in ("\n", "\t") or ord(ch) >= 0x20)
    if len(cleaned) > limit:
        cleaned = cleaned[:limit] + "\n...[truncated]"
    return cleaned


def locate_key(key_pair: str) -> Path:
    home = Path.home()
    dirs = [p for p in (home / ".ssh", home / "Desktop", home / "Downloads", home / "Documents") if p.is_dir()]
    found = modelarts_workers.find_private_key(key_pair, dirs)
    if found is None:
        raise RuntimeError(f"Private key matching {key_pair!r} not found")
    return found


def pick_ssh_bin() -> str:
    win_ssh = Path("C:/Windows/System32/OpenSSH/ssh.exe")
    if win_ssh.is_file():
        return str(win_ssh)
    return modelarts_workers.find_openssh_tool("ssh") or "ssh"


def run_entry_ssh(ssh_bin: str, entry: dict, key_file: Path, remote_cmd: str, timeout: int, stdin_bytes: bytes | None = None) -> dict:
    cmd = [
        ssh_bin,
        *([] if stdin_bytes is not None else ["-n"]),
        *modelarts_workers.entry_ssh_base_opts(key_file, entry["port"]),
        f"{entry['user']}@{entry['host']}",
        remote_cmd,
    ]
    t0 = time.monotonic()
    try:
        proc = subprocess.run(cmd, input=stdin_bytes, capture_output=True, timeout=timeout)
        return {
            "ok": proc.returncode == 0,
            "rc": proc.returncode,
            "elapsed_s": round(time.monotonic() - t0, 2),
            "stdout": sanitize(proc.stdout, 120000),
            "stderr": sanitize(proc.stderr, 4000),
            "timed_out": False,
        }
    except subprocess.TimeoutExpired as exc:
        return {
            "ok": False,
            "rc": None,
            "elapsed_s": round(time.monotonic() - t0, 2),
            "stdout": sanitize(exc.stdout, 2000),
            "stderr": sanitize(exc.stderr, 2000),
            "timed_out": True,
        }


def emit_and_exit(ok: bool, payload: dict) -> int:
    if ok:
        text = json.dumps(payload, ensure_ascii=False, indent=2)
        if len(text.encode("utf-8")) > 60000:
            text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        if len(text.encode("utf-8")) > 62000:
            text = text.encode("utf-8")[:61900].decode("utf-8", errors="ignore") + "...[truncated]"
        sys.stdout.write(text + "\n")
        return 0
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    encoded = text.encode("utf-8")
    if len(encoded) > 2700:
        text = encoded[:2650].decode("utf-8", errors="ignore") + "...[truncated]"
    sys.stderr.write(text + "\n")
    return 1


ALL_WORKERS_RUNNER = r'''
import base64, concurrent.futures, json, os, subprocess, time

workers = __WORKERS__
bash_b64 = __BASH_B64__
worker_timeout = __WORKER_TIMEOUT__
per_worker_out_limit = __OUT_LIMIT__
t0 = time.monotonic()

def run_one(item):
    rank, w = item
    name = w["name"]
    host = w.get("ssh_target") or w["ip"]
    port = int(w["port"])
    wt0 = time.monotonic()
    remote_bash = (
        f"export MA_NODE_RANK={rank} MA_WORKER_NAME={name} MA_WORKER_IP={host}; "
        f"bash -lc \"$(echo {bash_b64} | base64 -d)\""
    )
    if rank == 0:
        cmd = ["bash", "-lc", remote_bash]
    else:
        cmd = [
            "ssh", "-n", "-p", str(port),
            "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            f"root@{host}", remote_bash,
        ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=worker_timeout)
        out = proc.stdout.replace("\r\n", "\n")
        err = proc.stderr.replace("\r\n", "\n")
        return {
            "name": name,
            "node_rank": rank,
            "ip": host,
            "port": port,
            "ok": proc.returncode == 0,
            "rc": proc.returncode,
            "elapsed_s": round(time.monotonic() - wt0, 2),
            "stdout": out[-per_worker_out_limit:] if len(out) > per_worker_out_limit else out,
            "stderr": err[-2000:] if len(err) > 2000 else err,
            "timed_out": False,
        }
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or ""))
        err = (exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or ""))
        return {
            "name": name,
            "node_rank": rank,
            "ip": host,
            "port": port,
            "ok": False,
            "rc": None,
            "elapsed_s": round(time.monotonic() - wt0, 2),
            "stdout": out[-1500:],
            "stderr": err[-1500:],
            "timed_out": True,
        }

with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(workers))) as ex:
    results = list(ex.map(run_one, enumerate(workers)))

payload = {
    "all_ok": bool(results) and all(r["ok"] for r in results),
    "remote_elapsed_s": round(time.monotonic() - t0, 2),
    "workers": results,
}
print("__MA_EXEC_JSON__" + json.dumps(payload, ensure_ascii=False))
'''


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))

    action = args["action"]
    entry = args["entry"]
    key_pair = args["key_pair"]
    timeout = int(args.get("timeout", 180))

    try:
        key_file = locate_key(key_pair)
    except Exception as exc:
        return emit_and_exit(False, {"stage": "locate_key", "error": str(exc)})

    ssh_bin = pick_ssh_bin()

    if action == "entry_bash":
        script = args["script"]
        b64 = base64.b64encode(script.encode("utf-8")).decode("ascii")
        remote_cmd = (
            f"python3 -c \"import base64,subprocess,sys; "
            f"p=subprocess.run(['bash','-lc',base64.b64decode('{b64}').decode('utf-8')],capture_output=True,text=True); "
            f"print('__MA_RES__' + __import__('json').dumps({{'rc':p.returncode,'stdout':p.stdout[-45000:],'stderr':p.stderr[-3000:]}}))\""
        )
        res = run_entry_ssh(ssh_bin, entry, key_file, remote_cmd, timeout=timeout)
        lines = [ln for ln in res["stdout"].splitlines() if ln.startswith("__MA_RES__")]
        if not lines:
            return emit_and_exit(False, {
                "stage": "entry_bash",
                "rc": res["rc"],
                "timed_out": res["timed_out"],
                "stderr": res["stderr"][-1200:],
                "stdout": res["stdout"][-800:],
            })
        inner = json.loads(lines[-1].removeprefix("__MA_RES__"))
        inner["elapsed_s"] = res["elapsed_s"]
        if args.get("check_green"):
            inner["green_user"] = os.environ.get("USERNAME") or os.environ.get("USER") or ""
            g = subprocess.run(["git", "--version"], capture_output=True, text=True)
            inner["green_git"] = sanitize(g.stdout.strip(), 120) if g.returncode == 0 else "missing"
            if args.get("green_git_probe"):
                gp = subprocess.run(
                    ["git", "ls-remote", "--heads", args["green_git_probe"]],
                    capture_output=True, text=True, timeout=20,
                )
                inner["green_git_probe_ok"] = gp.returncode == 0
                inner["green_git_probe_out"] = sanitize(gp.stdout if gp.returncode == 0 else gp.stderr, 400)
        ok = inner["rc"] == 0
        return emit_and_exit(ok, inner)

    if action == "all_workers_bash":
        workers = args["workers"]
        script = args["script"]
        worker_timeout = int(args.get("worker_timeout", max(30, timeout - 20)))
        out_limit = int(args.get("per_worker_out_limit", 5000))
        bash_b64 = base64.b64encode(script.encode("utf-8")).decode("ascii")
        py_src = (
            ALL_WORKERS_RUNNER
            .replace("__WORKERS__", repr(workers))
            .replace("__BASH_B64__", repr(bash_b64))
            .replace("__WORKER_TIMEOUT__", repr(worker_timeout))
            .replace("__OUT_LIMIT__", repr(out_limit))
        )
        py_b64 = base64.b64encode(py_src.encode("utf-8")).decode("ascii")
        remote_cmd = f"python3 -c \"import base64; exec(base64.b64decode('{py_b64}').decode('utf-8'))\""
        res = run_entry_ssh(ssh_bin, entry, key_file, remote_cmd, timeout=timeout)
        lines = [ln for ln in res["stdout"].splitlines() if ln.startswith("__MA_EXEC_JSON__")]
        if not lines:
            return emit_and_exit(False, {
                "stage": "all_workers_bash",
                "rc": res["rc"],
                "timed_out": res["timed_out"],
                "elapsed_s": res["elapsed_s"],
                "stderr": res["stderr"][-1200:],
                "stdout": res["stdout"][-800:],
            })
        data = json.loads(lines[-1].removeprefix("__MA_EXEC_JSON__"))
        data["entry_elapsed_s"] = res["elapsed_s"]
        if data.get("all_ok"):
            return emit_and_exit(True, data)
        compact = {
            "stage": "all_workers_bash_failed",
            "entry_elapsed_s": data["entry_elapsed_s"],
            "workers": [
                {
                    "name": w["name"],
                    "rank": w["node_rank"],
                    "ok": w["ok"],
                    "rc": w["rc"],
                    "to": w["timed_out"],
                    "t": w["elapsed_s"],
                    "out": sanitize(w.get("stdout"), 220),
                    "err": sanitize(w.get("stderr"), 220),
                }
                for w in data["workers"]
            ],
        }
        return emit_and_exit(False, compact)

    if action == "green_git_upload":
        repo_url = args["repo_url"]
        branch = args["branch"]
        remote_dest = args["remote_dest"]
        expected_sha = args.get("expected_sha")
        workers = args.get("workers") or []
        t0 = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="ma-git-upload-") as tmp:
            clone_dir = Path(tmp) / "repo"
            clone_cmd = ["git", "clone", "--depth", "1", "-b", branch, repo_url, str(clone_dir)]
            cp = subprocess.run(clone_cmd, capture_output=True, text=True, timeout=120)
            if cp.returncode != 0:
                return emit_and_exit(False, {
                    "stage": "green_git_clone",
                    "rc": cp.returncode,
                    "stderr": sanitize(cp.stderr, 1200),
                })
            sha_p = subprocess.run(["git", "-C", str(clone_dir), "rev-parse", "HEAD"], capture_output=True, text=True, check=True)
            actual_sha = sha_p.stdout.strip()
            if expected_sha and actual_sha != expected_sha:
                return emit_and_exit(False, {
                    "stage": "sha_mismatch",
                    "expected": expected_sha,
                    "actual": actual_sha,
                })
            submodules = args.get("submodules") or []
            if submodules:
                sm_cmd = ["git", "-C", str(clone_dir), "submodule", "update", "--init", "--depth", "1", *submodules]
                smp = subprocess.run(sm_cmd, capture_output=True, text=True, timeout=180)
                if smp.returncode != 0:
                    return emit_and_exit(False, {
                        "stage": "green_git_submodules",
                        "rc": smp.returncode,
                        "stderr": sanitize(smp.stderr, 1200),
                    })
            # Pack without .git using python tarfile (portable on Windows)
            import tarfile
            archive = Path(tmp) / "repo.tar.gz"
            def _filt(ti: tarfile.TarInfo) -> tarfile.TarInfo | None:
                parts = Path(ti.name).parts
                if any(p in {".git", "__pycache__", ".build"} for p in parts):
                    return None
                return ti
            with tarfile.open(archive, "w:gz") as tf:
                for child in sorted(clone_dir.iterdir()):
                    if child.name == ".git":
                        continue
                    tf.add(str(child), arcname=child.name, filter=_filt)
            archive_bytes = archive.stat().st_size
            parent_q = shlex.quote(str(Path(remote_dest).parent).replace("\\", "/"))
            dest_q = shlex.quote(remote_dest)
            stage_q = shlex.quote(f"{remote_dest}.stage.{os.getpid()}")
            old_q = shlex.quote(f"{remote_dest}.old.{os.getpid()}")
            unpack_cmd = (
                f"set -e; mkdir -p {parent_q} {stage_q}; "
                f"tar -xzf - -C {stage_q}; "
                f"printf '%s\\n' {shlex.quote(actual_sha)} > {stage_q}/.deployed_commit; "
                f"if [ -e {dest_q} ]; then mv {dest_q} {old_q}; fi; "
                f"mv {stage_q} {dest_q}; rm -rf {old_q}; echo __MA_UPLOAD_OK__"
            )
            with open(archive, "rb") as f_in:
                up = run_entry_ssh(ssh_bin, entry, key_file, unpack_cmd, timeout=timeout, stdin_bytes=f_in.read())
            if not up["ok"] or "__MA_UPLOAD_OK__" not in up["stdout"]:
                return emit_and_exit(False, {
                    "stage": "tar_ssh_upload",
                    "rc": up["rc"],
                    "timed_out": up["timed_out"],
                    "stderr": up["stderr"][-1000:],
                    "stdout": up["stdout"][-500:],
                })
            # Refresh peer NFS cache
            if len(workers) > 1:
                peers = [(w["ip"], int(w["port"])) for w in workers[1:]]
                ref_cmd = (
                    "python3 -c \"import concurrent.futures,shlex,subprocess; "
                    f"peers={peers!r}; d=shlex.quote({remote_dest!r}); "
                    "ex=concurrent.futures.ThreadPoolExecutor(max_workers=8); "
                    "list(ex.map(lambda p: subprocess.run(['ssh','-n','-p',str(p[1]),'-o','BatchMode=yes','-o','StrictHostKeyChecking=no','-o','UserKnownHostsFile=/dev/null',f'root@{p[0]}',f'ls {d} >/dev/null 2>&1 || true'],capture_output=True,timeout=10), peers)); "
                    "print('__REF_OK__')\""
                )
                run_entry_ssh(ssh_bin, entry, key_file, ref_cmd, timeout=30)
            return emit_and_exit(True, {
                "ok": True,
                "repo_url": repo_url,
                "branch": branch,
                "commit": actual_sha,
                "remote_dest": remote_dest,
                "archive_bytes": archive_bytes,
                "elapsed_s": round(time.monotonic() - t0, 2),
            })

    return emit_and_exit(False, {"stage": "unknown_action", "action": action})


if __name__ == "__main__":
    raise SystemExit(main())
