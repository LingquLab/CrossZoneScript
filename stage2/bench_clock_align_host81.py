"""Green launcher: run official graph clock-align benchmark (Dispatch D0/D1 + Combine V0/V1/V2) on .81."""

import json
import os
import pathlib
import shutil
import subprocess
import sys

HOST = "90.90.93.81"
OPT_MASK = "15"
REMOTE_ROOT = "/root/deepep-build-validation/ubx-ep16-combine-stage2-c8fa5f5-host81-v1"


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


def upload_text(pref, remote_path, content):
    cmd = f"mkdir -p $(dirname {remote_path}) && cat > {remote_path}"
    p = subprocess.run([*pref, cmd], input=content, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=60)
    if p.returncode != 0:
        raise RuntimeError(f"upload {remote_path} failed: {p.stderr[-300:]}")


def main():
    here = pathlib.Path(__file__).resolve().parent
    pref = find_ssh(HOST)
    upload_text(pref, f"{REMOTE_ROOT}/bench-scripts/remote_bench_clock_align_host81.py",
                (here / "remote_bench_clock_align_host81.py").read_text(encoding="utf-8"))
    upload_text(pref, f"{REMOTE_ROOT}/bench-scripts/npu_bench_combine_clock_align.py",
                (here / "npu_bench_combine_clock_align.py").read_text(encoding="utf-8"))

    cmd = f"DEEPEP_UBX_EP16_COMBINE_OPT_MASK={OPT_MASK} python3 {REMOTE_ROOT}/bench-scripts/remote_bench_clock_align_host81.py"
    if "--with-dispatch" in sys.argv:
        cmd += " --with-dispatch"
    p = subprocess.run([*pref, cmd], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=1700)
    if p.returncode == 0 and p.stdout.strip():
        line = p.stdout.strip().splitlines()[-1]
        assert len(line.encode("utf-8")) < 3400
        sys.stdout.write(line + "\n")
    else:
        out = {"status": "BENCH_FAILED", "rc": p.returncode, "out": p.stdout[-400:], "err": p.stderr[-600:]}
        sys.stdout.write(json.dumps(out, ensure_ascii=True, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    main()
