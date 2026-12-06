"""Green launcher: fetch pinned DeepEP combine commit, upload to .81, and build wheel+venv."""

import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

HOST = "90.90.93.81"
REPO_URL = "https://github.com/qizhiliu0639/DeepEP.git"
BRANCH = "codex/ubx-ep16-combine-v0"
EXPECTED_SHA = "880697483e9808abe75df87ad23cd7a90e84f7c1"
REMOTE_ROOT = "/root/deepep-build-validation/ubx-ep16-combine-8806974-host81-v1"


def find_ssh(host):
    windir = os.environ.get("WINDIR") or r"C:\Windows"
    win_ssh = pathlib.Path(windir) / "System32" / "OpenSSH" / "ssh.exe"
    exes = [str(win_ssh)] if win_ssh.is_file() else []
    w = shutil.which("ssh")
    if w and os.path.isfile(w) and all(os.path.normcase(os.path.abspath(w)) != os.path.normcase(os.path.abspath(e)) for e in exes):
        exes.append(w)
    keys = []
    for base in (os.environ.get("USERPROFILE"), os.path.expanduser("~")):
        if not base:
            continue
        d = pathlib.Path(base) / ".ssh"
        for name in ("id_ed25519_deploy", "id_ed25519", "id_rsa"):
            p = d / name
            if p.is_file() and str(p) not in keys:
                keys.append(str(p))
    opts = ["-T", "-o", "BatchMode=yes", "-o", "PreferredAuthentications=publickey",
            "-o", "StrictHostKeyChecking=accept-new", "-o", "UpdateHostKeys=no", "-o", "ConnectTimeout=10",
            "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=4"]
    for exe in exes:
        for k in keys:
            pref = [exe, *opts, "-i", k, "-o", "IdentitiesOnly=yes", f"root@{host}"]
            if subprocess.run([*pref, "true"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15).returncode == 0:
                return pref
    raise RuntimeError(f"SSH failed for {host}")


def main():
    remote_py = (pathlib.Path(__file__).resolve().parent / "remote_build_combine_host81.py").read_text(encoding="utf-8")
    pref = find_ssh(HOST)

    with tempfile.TemporaryDirectory(prefix="deepep-combine-src-") as tmp:
        clone_dir = pathlib.Path(tmp) / "DeepEP"
        subprocess.run(
            ["git", "-c", "http.sslVerify=false", "clone", "--depth", "1", "--branch", BRANCH, REPO_URL, str(clone_dir)],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120,
        )
        head = subprocess.check_output(["git", "-C", str(clone_dir), "rev-parse", "HEAD"], text=True).strip()
        if head != EXPECTED_SHA:
            raise RuntimeError(f"HEAD mismatch: got {head}, expected {EXPECTED_SHA}")
        tar_bytes = subprocess.check_output(["git", "-C", str(clone_dir), "archive", "--format=tar", "HEAD"])

    # Create fresh remote root (fails if already exists) and unpack source tar.
    mk_cmd = f"mkdir {REMOTE_ROOT} && mkdir {REMOTE_ROOT}/source && tar -xf - -C {REMOTE_ROOT}/source"
    up = subprocess.run([*pref, mk_cmd], input=tar_bytes, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    if up.returncode != 0:
        out = {"status": "UPLOAD_FAILED", "rc": up.returncode, "err": up.stderr.decode("utf-8", errors="replace")[-600:]}
        sys.stdout.write(json.dumps(out, ensure_ascii=True, separators=(",", ":")) + "\n")
        return

    # Run remote build script.
    bp = subprocess.run([*pref, "python3 -"], input=remote_py, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=1500)
    if bp.returncode == 0 and bp.stdout.strip():
        line = bp.stdout.strip().splitlines()[-1]
        assert len(line.encode("utf-8")) < 3200
        sys.stdout.write(line + "\n")
    else:
        out = {"status": "REMOTE_EXEC_FAILED", "rc": bp.returncode, "out": bp.stdout[-400:], "err": bp.stderr[-600:]}
        sys.stdout.write(json.dumps(out, ensure_ascii=True, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    main()
