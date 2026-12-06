"""Bounded (<2.5 KB) remote error/diagnostic extractor for verify logs on .81."""

import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

HOST = "90.90.93.81"
LOG_PATH = "/root/deepep-build-validation/ubx-ep16-combine-7c4b0cc-host81-v1/verify-logs/combine_worker.log"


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
import json, pathlib, re, sys
p = pathlib.Path(sys.argv[1])
txt = p.read_text(encoding="utf-8", errors="replace")
lines = txt.splitlines()
hits = []
for i, ln in enumerate(lines):
    if re.search(r"error:|fatal error:|AssertionError|RuntimeError|ValueError|Exception|Traceback|failed to compile|Compile failed", ln, re.I):
        hits.append((i, ln))
        if len(hits) >= 25:
            break
snippet = []
seen = set()
for idx, _ in hits[:8]:
    for j in range(max(0, idx - 1), min(len(lines), idx + 4)):
        if j not in seen:
            seen.add(j)
            snippet.append(f"{j+1}: {lines[j][:220]}")
out = {"bytes": len(txt), "lines": len(lines), "head": [l[:160] for l in lines[:8]], "diag": snippet[:30]}
s = json.dumps(out, ensure_ascii=True, separators=(",", ":"))
if len(s) > 2800:
    out["diag"] = out["diag"][:16]
    s = json.dumps(out, ensure_ascii=True, separators=(",", ":"))
print(s)
'''


def main():
    pref = find_ssh(HOST)
    p = subprocess.run([*pref, f"python3 - {LOG_PATH}"], input=REMOTE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30)
    if p.returncode == 0 and p.stdout.strip():
        sys.stdout.write(p.stdout.strip().splitlines()[-1] + "\n")
    else:
        sys.stdout.write(json.dumps({"rc": p.returncode, "err": p.stderr[-400:]}, ensure_ascii=True) + "\n")


if __name__ == "__main__":
    main()
