"""Read-only probe of .81 idle status and .188 build/python/third-party readiness."""

import json
import os
import pathlib
import shutil
import subprocess
import sys

HOSTS = ["90.90.93.81", "90.90.93.188"]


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
import concurrent.futures, glob, json, os, re, subprocess
smi = subprocess.run(["npu-smi", "info", "-m"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=15)
maps = [(int(a[0]), int(a[2])) for ln in smi.stdout.splitlines() for a in [ln.split()] if len(a) >= 5 and all(x.isdigit() for x in a[:4])]
def probe(mc):
    b, c = mc
    pa = ["npu-smi", "info", "-t", "proc-mem", "-i", str(b)] + (["-c", str(c)] if c else [])
    p = subprocess.run(pa, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=10)
    return len(re.findall(r"Process id\s*:\s*(\d+)", p.stdout, re.I))
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    busy = sum(pool.map(probe, maps))
pys = sorted(set(glob.glob("/root/deepep-build-validation/*/runtime/bin/python") + glob.glob("/home/*/envs/*/bin/python") + glob.glob("/root/miniforge3/envs/*/bin/python") + glob.glob("/opt/*/envs/*/bin/python")))
tps = sorted(glob.glob("/root/deepep-build-validation/*/source/third-party"))
canns = [p for p in ["/usr/local/Ascend/cann-9.3.0", "/usr/local/Ascend/ascend-toolkit/latest"] if os.path.isfile(p + "/set_env.sh")]
sdks = sorted(glob.glob("/root/deepep-build-validation/*/shmem/deepep-sdk.json") + glob.glob("/root/deepep-build-validation/*/sdk/deepep-sdk.json"))
print(json.dumps({"busy": busy, "pys": pys[:6], "tps": tps[:4], "canns": canns, "sdks": sdks[:4]}, ensure_ascii=True, separators=(",", ":")))
'''


def main():
    out = {}
    for h in HOSTS:
        pref = find_ssh(h)
        p = subprocess.run([*pref, "python3 -"], input=REMOTE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30)
        out[h] = json.loads(p.stdout.strip().splitlines()[-1]) if p.returncode == 0 and p.stdout.strip() else {"rc": p.returncode}
    sys.stdout.write(json.dumps(out, ensure_ascii=True, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    main()
