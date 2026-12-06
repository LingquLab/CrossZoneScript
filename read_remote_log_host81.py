"""Bounded (<2.5 KB) remote error/diagnostic extractor for verify logs on .81."""

import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

HOST = "90.90.93.81"
LOG_DIR = "/root/deepep-build-validation/ubx-ep16-combine-8806974-host81-v1/verify-logs"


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
            "-o", "StrictHostKeyChecking=accept-new", "-o", "UpdateHostKeys=no", "-o", "ConnectTimeout=10"]
    for exe in exes:
        for k in keys:
            pref = [exe, *opts, "-i", k, "-o", "IdentitiesOnly=yes", f"root@{host}"]
            if subprocess.run([*pref, "true"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15).returncode == 0:
                return pref
    raise RuntimeError(f"SSH failed for {host}")


REMOTE = r'''
import glob, json, os, pathlib, re, sys
d = pathlib.Path(sys.argv[1])
p = d / "combine_worker.log"
txt = p.read_text(encoding="utf-8", errors="replace") if p.is_file() else ""
lines = [l for l in txt.splitlines() if re.search(r"error|trap|assert|507035|Trace|File ", l, re.I)]
plogs = sorted(glob.glob("/root/ascend/log/debug/plog/plog-*.log"), key=os.path.getmtime, reverse=True)[:4]
p_hits = []
for pl in plogs:
    for ln in pathlib.Path(pl).read_text(encoding="utf-8", errors="replace").splitlines():
        if re.search(r"507035|trap|exception|vec|ub|addr|pc|ai core|dispatch_jit|error info", ln, re.I) and "ERROR" in ln:
            p_hits.append(ln[:200])
            if len(p_hits) >= 10:
                break
    if len(p_hits) >= 10:
        break
out = {"w_lines": [l[:180] for l in lines[:8]], "plog": p_hits[:10]}
print(json.dumps(out, ensure_ascii=True, separators=(",", ":")))
'''


def main():
    pref = find_ssh(HOST)
    p = subprocess.run([*pref, f"python3 - {LOG_DIR}"], input=REMOTE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30)
    if p.returncode == 0 and p.stdout.strip():
        sys.stdout.write(p.stdout.strip().splitlines()[-1] + "\n")
    else:
        sys.stdout.write(json.dumps({"rc": p.returncode, "err": p.stderr[-400:]}, ensure_ascii=True) + "\n")


if __name__ == "__main__":
    main()
