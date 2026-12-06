"""Compact (<2.5 KB) live preflight of 90.90.93.81 and 90.90.93.188."""

import concurrent.futures
import json
import os
import pathlib
import shutil
import subprocess
import sys

HOSTS = ["90.90.93.81", "90.90.93.188"]

REMOTE = r'''
import concurrent.futures, glob, json, os, pathlib, re, shlex, subprocess

def run(cmd, timeout=10):
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout)
        return {"rc": p.returncode, "out": p.stdout, "err": p.stderr}
    except Exception as e:
        return {"rc": -1, "out": "", "err": str(e)}

res = {"hostname": run(["hostname"])["out"].strip()}
df = run(["df", "-h", "/"])["out"].splitlines()
res["df"] = df[-1].split()[3:5] if len(df) >= 2 else []

smi_m = run(["npu-smi", "info", "-m"], timeout=10)
maps = []
for ln in smi_m["out"].splitlines():
    a = ln.split()
    if len(a) >= 5 and all(x.isdigit() for x in a[:4]):
        maps.append((int(a[0]), int(a[2])))
res["phy"] = len(maps)

def probe(mc):
    b, c = mc
    ha = ["npu-smi", "info", "-t", "health", "-i", str(b)] + (["-c", str(c)] if c else [])
    pa = ["npu-smi", "info", "-t", "proc-mem", "-i", str(b)] + (["-c", str(c)] if c else [])
    h = run(ha, 6)
    p = run(pa, 6)
    ok = h["rc"] == 0 and any("health status" in l.lower() and "ok" in l.lower() for l in h["out"].splitlines())
    pids = re.findall(r"Process id\s*:\s*(\d+)", p["out"], re.I)
    return (b, ok, p["rc"] == 0 and not pids)

with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    cards = list(pool.map(probe, maps))
res["ok16"] = len(cards) == 16 and all(x[1] for x in cards)
res["idle16"] = len(cards) == 16 and all(x[2] for x in cards)
res["busy"] = [x[0] for x in cards if not x[2]]

canns = [p for p in [
    "/root/deepep-build-validation/polish-host81-frozenA-env-v1/cann-frozenA",
    "/usr/local/Ascend/cann-9.3.0",
    "/usr/local/Ascend/ascend-toolkit/latest",
] if os.path.isfile(os.path.join(p, "lib64", "libascendcl.so"))]
res["cann"] = canns
res["vec56"] = False
if canns:
    acl_py = (
        "import ctypes,json,sys;"
        "l=ctypes.CDLL(sys.argv[1]+'/lib64/libascendcl.so');"
        "c=ctypes.c_int32(-1);l.aclrtGetDeviceCount.argtypes=[ctypes.POINTER(ctypes.c_int32)];"
        "l.aclrtGetDeviceCount(ctypes.byref(c));"
        "l.aclInit.argtypes=[ctypes.c_char_p];irc=l.aclInit(None);"
        "l.aclrtGetDeviceInfo.argtypes=[ctypes.c_uint32,ctypes.c_int,ctypes.POINTER(ctypes.c_int64)];"
        "vs=[];"
        "\nfor i in range(max(0,min(16,c.value))):\n"
        " v=ctypes.c_int64(-1);rc=l.aclrtGetDeviceInfo(i,201,ctypes.byref(v));vs.append(int(v.value) if rc==0 else -1)\n"
        "if irc==0: l.aclFinalize()\n"
        "print(json.dumps([int(c.value),vs]))"
    )
    se = os.path.join(canns[0], "set_env.sh")
    cmd = (f"source {shlex.quote(se)} >/dev/null 2>&1; " if os.path.isfile(se) else "") + "exec " + shlex.join(["/usr/bin/python3", "-c", acl_py, canns[0]])
    q = run(["bash", "--noprofile", "--norc", "-c", cmd], 20)
    if q["rc"] == 0 and q["out"].strip():
        try:
            cnt, vs = json.loads(q["out"].splitlines()[-1])
            res["vec56"] = (cnt == 16 and vs == [56] * 16)
        except Exception:
            pass

res["sdk"] = [p for p in [
    "/root/deepep-build-validation/polish-host81-frozenA-env-v1/sdk",
    "/root/deepep-build-validation/frozen-A-sdk-host188-v1/shmem",
] if os.path.isdir(p)]
res["py"] = [p for p in [
    "/root/deepep-build-validation/polish-host81-frozenA-env-v1/runtime/bin/python",
    "/home/miniforge3/envs/tyf_py311/bin/python",
    "/root/deepep-build-validation/ep16-2x8p-3bcc45d9a160-host188-frozenA-v1/runtime/bin/python",
] if os.path.isfile(p)]
res["src"] = [p for p in sorted(glob.glob("/root/deepep-build-validation/*/source")) if os.path.isdir(os.path.join(p, "third-party", "catlass")) and os.path.isdir(os.path.join(p, "third-party", "deep_jit"))][:3]
ps = run(["ps", "-eo", "comm", "--no-headers"], 5)["out"].splitlines()
res["procs"] = sorted(set(c.strip() for c in ps if re.search(r"torch|msprof|deepep|cmake|bisheng", c, re.I)))[:8]
print(json.dumps(res, separators=(",", ":")))
'''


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
            "-o", "StrictHostKeyChecking=accept-new", "-o", "UpdateHostKeys=no", "-o", "ConnectTimeout=8"]
    for exe in exes:
        for k in keys:
            pref = [exe, *opts, "-i", k, "-o", "IdentitiesOnly=yes", f"root@{host}"]
            if subprocess.run([*pref, "true"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=12).returncode == 0:
                return pref
        pref = [exe, *opts, f"root@{host}"]
        if subprocess.run([*pref, "true"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=12).returncode == 0:
            return pref
    return None


def one(host):
    pref = find_ssh(host)
    if not pref:
        return {"host": host, "ssh": False}
    p = subprocess.run([*pref, "python3 -"], input=REMOTE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=45)
    if p.returncode == 0 and p.stdout.strip():
        return {"host": host, "ssh": True, "d": json.loads(p.stdout)}
    return {"host": host, "ssh": False, "rc": p.returncode}


def main():
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        rows = list(pool.map(one, HOSTS))
    out = json.dumps(rows, ensure_ascii=True, separators=(",", ":"))
    assert len(out.encode("utf-8")) < 3200, len(out)
    sys.stdout.write(out + "\n")


if __name__ == "__main__":
    main()
