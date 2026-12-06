"""Read-only preflight probe of 90.90.93.81 and 90.90.93.188 for EP16 Combine validation."""

import concurrent.futures
import json
import os
import pathlib
import shutil
import subprocess
import sys

HOSTS = ["90.90.93.81", "90.90.93.188"]

REMOTE_PREFLIGHT = r'''
import concurrent.futures, glob, json, os, pathlib, re, shlex, subprocess

def run(cmd, timeout=10):
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout)
        return {"rc": p.returncode, "out": p.stdout, "err": p.stderr}
    except subprocess.TimeoutExpired:
        return {"rc": -124, "out": "", "err": "timeout"}
    except Exception as e:
        return {"rc": -1, "out": "", "err": str(e)}

res = {}
res["hostname"] = run(["hostname"])["out"].strip()
res["uptime"] = run(["uptime"])["out"].strip()
res["df_root"] = run(["df", "-h", "/"])["out"].splitlines()[-1] if run(["df", "-h", "/"])["out"].strip() else ""

smi_m = run(["npu-smi", "info", "-m"], timeout=10)
maps = []
for ln in smi_m["out"].splitlines():
    a = ln.split()
    if len(a) >= 5 and all(x.isdigit() for x in a[:4]):
        maps.append({"board": int(a[0]), "chip": int(a[2]), "physical": int(a[3]), "name": " ".join(a[4:])})
res["physical_count"] = len(maps)

def probe_card(m):
    b, c = m["board"], m["chip"]
    h_args = ["npu-smi", "info", "-t", "health", "-i", str(b)]
    p_args = ["npu-smi", "info", "-t", "proc-mem", "-i", str(b)]
    if c != 0:
        h_args += ["-c", str(c)]
        p_args += ["-c", str(c)]
    h = run(h_args, timeout=6)
    p = run(p_args, timeout=6)
    ok = (h["rc"] == 0 and any("health status" in ln.lower() and "ok" in ln.lower() for ln in h["out"].splitlines()))
    pids = [int(x) for x in re.findall(r"Process id\s*:\s*(\d+)", p["out"], re.I)]
    return {"board": b, "health_ok": ok, "proc_rc": p["rc"], "pids": pids}

with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    cards = list(pool.map(probe_card, maps))
res["all16_mapped"] = len(maps) == 16
res["all16_health_ok"] = len(cards) == 16 and all(x["health_ok"] for x in cards)
res["all16_idle"] = len(cards) == 16 and all(x["proc_rc"] == 0 and not x["pids"] for x in cards)
res["busy_boards"] = [x["board"] for x in cards if x["pids"] or x["proc_rc"] != 0]
res["unhealthy_boards"] = [x["board"] for x in cards if not x["health_ok"]]

# Check vector cores via ACL on existing CANN
cann_candidates = [
    "/root/deepep-build-validation/polish-host81-frozenA-env-v1/cann-frozenA",
    "/usr/local/Ascend/cann-9.3.0",
    "/usr/local/Ascend/ascend-toolkit/latest",
]
cann_found = [p for p in cann_candidates if os.path.isfile(os.path.join(p, "lib64", "libascendcl.so"))]
res["cann_found"] = cann_found
if cann_found:
    cr = cann_found[0]
    acl_py = r"""
import ctypes, json, pathlib, sys
r = pathlib.Path(sys.argv[1])
acl = ctypes.CDLL(str(r / "lib64/libascendcl.so"))
cnt = ctypes.c_int32(-1)
acl.aclrtGetDeviceCount.argtypes = [ctypes.POINTER(ctypes.c_int32)]
rc = int(acl.aclrtGetDeviceCount(ctypes.byref(cnt)))
acl.aclInit.argtypes = [ctypes.c_char_p]
irc = int(acl.aclInit(None))
acl.aclrtGetDeviceInfo.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.POINTER(ctypes.c_int64)]
vcs = []
for i in range(max(0, min(16, cnt.value))):
    v = ctypes.c_int64(-1)
    ec = int(acl.aclrtGetDeviceInfo(i, 201, ctypes.byref(v)))
    vcs.append(int(v.value) if ec == 0 else -1)
if irc == 0:
    acl.aclFinalize()
print(json.dumps({"rc": rc, "logical": int(cnt.value), "vcs": vcs}))
"""
    se = os.path.join(cr, "set_env.sh")
    cmd = (f"source {shlex.quote(se)} >/dev/null 2>&1; " if os.path.isfile(se) else "") + "exec " + shlex.join(["/usr/bin/python3", "-c", acl_py, cr])
    q = run(["bash", "--noprofile", "--norc", "-c", cmd], timeout=25)
    try:
        acl_info = json.loads(q["out"].splitlines()[-1]) if q["rc"] == 0 and q["out"].strip() else {"err": q["err"][-200:]}
    except Exception as e:
        acl_info = {"err": str(e)}
    res["acl"] = acl_info
    res["all16_vec56"] = acl_info.get("logical") == 16 and acl_info.get("vcs") == [56] * 16

# Check existing build assets (SDK, python, submodules)
assets = {}
for p in [
    "/root/deepep-build-validation/polish-host81-frozenA-env-v1/sdk",
    "/root/deepep-build-validation/polish-host81-frozenA-env-v1/cann-frozenA",
    "/root/deepep-build-validation/polish-host81-frozenA-env-v1/runtime/bin/python",
    "/home/miniforge3/envs/tyf_py311/bin/python",
    "/root/deepep-build-validation/frozen-A-sdk-host188-v1/shmem",
    "/root/deepep-build-validation/ep16-2x8p-3bcc45d9a160-host188-frozenA-v1/runtime/bin/python",
    "/root/deepep-build-validation/ep16-2x8p-3bcc45d9a160-host188-frozenA-v1/source",
    "/root/deepep-build-validation/ubxmatrix-o5-6473-v1/source",
]:
    if os.path.exists(p):
        assets[p] = "dir" if os.path.isdir(p) else "file"
# Find any existing source dirs with third-party/catlass and third-party/deep_jit
tp_sources = []
for p in sorted(glob.glob("/root/deepep-build-validation/*/source"))[:20]:
    if os.path.isdir(os.path.join(p, "third-party", "catlass")) and os.path.isdir(os.path.join(p, "third-party", "deep_jit")):
        tp_sources.append(p)
res["assets"] = assets
res["reusable_third_party_sources"] = tp_sources[:6]

ps = run(["ps", "-eo", "pid,user,etime,comm", "--no-headers"], timeout=5)
res["compute_procs"] = [ln.strip() for ln in ps["out"].splitlines() if len(ln.split()) >= 4 and re.search(r"python|torch|msprof|deepep|tilexr|hccl|cmake|bisheng", ln.split()[3], re.I)][:20]

print(json.dumps(res, ensure_ascii=True))
'''


def find_ssh_prefix(host):
    windir = os.environ.get("WINDIR") or r"C:\Windows"
    win_ssh = pathlib.Path(windir) / "System32" / "OpenSSH" / "ssh.exe"
    exes = [str(win_ssh)] if win_ssh.is_file() else []
    w = shutil.which("ssh")
    if w and os.path.isfile(w) and all(os.path.normcase(os.path.abspath(w)) != os.path.normcase(os.path.abspath(e)) for e in exes):
        exes.append(w)
    keys = []
    seen = set()
    for base in (os.environ.get("USERPROFILE"), os.path.expanduser("~")):
        if not base:
            continue
        d = pathlib.Path(base) / ".ssh"
        if not d.is_dir():
            continue
        for name in ("id_ed25519_deploy", "id_ed25519", "id_rsa"):
            p = d / name
            if p.is_file():
                norm = os.path.normcase(str(p.resolve()))
                if norm not in seen:
                    seen.add(norm)
                    keys.append(p)
    opts = ["-T", "-o", "BatchMode=yes", "-o", "PreferredAuthentications=publickey",
            "-o", "StrictHostKeyChecking=accept-new", "-o", "UpdateHostKeys=no", "-o", "ConnectTimeout=8"]
    for exe in exes:
        for k in keys:
            pref = [exe, *opts, "-i", str(k), "-o", "IdentitiesOnly=yes", f"root@{host}"]
            p = subprocess.run([*pref, "true"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=12)
            if p.returncode == 0:
                return pref, k.name
        pref = [exe, *opts, f"root@{host}"]
        p = subprocess.run([*pref, "true"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=12)
        if p.returncode == 0:
            return pref, "default"
    return None, None


def probe_host(host):
    pref, key = find_ssh_prefix(host)
    if not pref:
        return {"host": host, "ssh_ok": False}
    p = subprocess.run([*pref, "python3 -"], input=REMOTE_PREFLIGHT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=45)
    if p.returncode == 0 and p.stdout.strip():
        try:
            data = json.loads(p.stdout)
        except ValueError:
            data = {"raw": p.stdout[:2000]}
        return {"host": host, "ssh_ok": True, "key": key, "data": data}
    return {"host": host, "ssh_ok": False, "rc": p.returncode, "err": p.stderr[:300]}


def main():
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        rows = list(pool.map(probe_host, HOSTS))
    sys.stdout.write(json.dumps({"hosts": rows}, ensure_ascii=True, indent=2) + "\n")


if __name__ == "__main__":
    main()
