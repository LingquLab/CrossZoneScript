"""Remote read-only Ascend NPU and host availability probe for 90.90.93.81."""

import concurrent.futures
import glob
import json
import os
import re
import shlex
import subprocess

ACL_QUERY = r"""
import ctypes, json, pathlib, sys
root = pathlib.Path(sys.argv[1])
out = {"root": str(root)}
try:
    acl = ctypes.CDLL(str(root / "lib64/libascendcl.so"))
    rt = ctypes.CDLL(str(root / "lib64/libruntime.so"))
    cnt = ctypes.c_int32(-1)
    acl.aclrtGetDeviceCount.argtypes = [ctypes.POINTER(ctypes.c_int32)]
    out["acl_count_rc"] = int(acl.aclrtGetDeviceCount(ctypes.byref(cnt)))
    out["acl_logical_count"] = int(cnt.value)
    phy_fn = rt.rtGetDevicePhyIdByIndex
    phy_fn.argtypes = [ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32)]
    phy_fn.restype = ctypes.c_int32
    n_check = min(max(16, cnt.value if cnt.value > 0 else 0), 32)
    lmap = []
    for i in range(n_check):
        v = ctypes.c_uint32(0xFFFFFFFF)
        rc = int(phy_fn(i, ctypes.byref(v)))
        lmap.append({"logical": i, "rc": rc, "physical": int(v.value) if rc == 0 else None})
    out["logical_to_physical"] = lmap
    acl.aclInit.argtypes = [ctypes.c_char_p]
    init_rc = int(acl.aclInit(None))
    out["acl_init_rc"] = init_rc
    acl.aclrtGetDeviceInfo.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.POINTER(ctypes.c_int64)]
    vcores = []
    for i in range(n_check):
        vc = ctypes.c_int64(-1)
        rc = int(acl.aclrtGetDeviceInfo(i, 201, ctypes.byref(vc)))
        vcores.append({"logical": i, "rc": rc, "vector_cores": int(vc.value) if rc == 0 else None})
    out["vector_cores"] = vcores
    if init_rc == 0:
        out["acl_finalize_rc"] = int(acl.aclFinalize())
except Exception as exc:
    out["error"] = str(exc)
print(json.dumps(out))
"""


def run(cmd, timeout=10):
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout)
        return {"rc": p.returncode, "out": p.stdout, "err": p.stderr}
    except subprocess.TimeoutExpired:
        return {"rc": -124, "out": "", "err": "timeout"}
    except Exception as exc:
        return {"rc": -1, "out": "", "err": str(exc)}


def main():
    res = {"host": "90.90.93.81", "read_only": True}
    res["hostname"] = run(["hostname"])["out"].strip()
    res["kernel"] = run(["uname", "-r"])["out"].strip()
    res["uptime"] = run(["uptime"])["out"].strip()
    res["df"] = run(["df", "-h", "/", "/root"])["out"].splitlines()[:6]
    res["free_m"] = run(["free", "-m"])["out"].splitlines()[:4]
    res["davinci_devices"] = sorted(os.path.basename(p) for p in glob.glob("/dev/davinci*"))

    versions = {}
    for p in [
        "/usr/local/Ascend/driver/version.info",
        "/usr/local/Ascend/cann-9.3.0/version.cfg",
        "/usr/local/Ascend/ascend-toolkit/latest/version.cfg",
        "/usr/local/Ascend/ascend-toolkit/latest/aarch64-linux/ascend_toolkit_install.info",
        "/usr/local/Ascend/ascend-toolkit/latest/x86_64-linux/ascend_toolkit_install.info",
    ] + sorted(glob.glob("/usr/local/Ascend/cann*/version.cfg"))[:3]:
        if os.path.isfile(p) and p not in versions:
            try:
                with open(p, "r", encoding="utf-8", errors="ignore") as f:
                    versions[p] = [ln.strip() for ln in f.read().splitlines() if ln.strip()][:12]
            except Exception as exc:
                versions[p] = [str(exc)]
    res["versions"] = versions

    smi_l = run(["npu-smi", "info", "-l"], timeout=10)
    smi_m = run(["npu-smi", "info", "-m"], timeout=10)
    smi_i = run(["npu-smi", "info"], timeout=10)
    res["npu_smi_l"] = {"rc": smi_l["rc"], "out": smi_l["out"][:2000], "err": smi_l["err"][:300]}
    res["npu_smi_m"] = {"rc": smi_m["rc"], "out": smi_m["out"][:3500], "err": smi_m["err"][:300]}
    res["npu_smi_info"] = {"rc": smi_i["rc"], "out": smi_i["out"][:9000], "err": smi_i["err"][:300]}

    maps = []
    for ln in smi_m["out"].splitlines():
        a = ln.split()
        if len(a) >= 5 and all(x.isdigit() for x in a[:4]):
            maps.append({
                "board": int(a[0]),
                "slot": int(a[1]),
                "chip": int(a[2]),
                "physical": int(a[3]),
                "name": " ".join(a[4:]),
            })
    res["physical_mapping_rows"] = len(maps)
    res["physical_mappings"] = maps

    cann_root = None
    for cand in ["/usr/local/Ascend/cann-9.3.0", "/usr/local/Ascend/ascend-toolkit/latest"] + sorted(glob.glob("/usr/local/Ascend/cann-*")):
        if os.path.isfile(os.path.join(cand, "lib64", "libascendcl.so")):
            cann_root = cand
            break
    res["cann_root_probed"] = cann_root

    if cann_root:
        set_env = os.path.join(cann_root, "set_env.sh")
        prefix = f"source {shlex.quote(set_env)} >/dev/null 2>&1; " if os.path.isfile(set_env) else ""
        bash_cmd = prefix + "exec " + shlex.join(["/usr/bin/python3", "-c", ACL_QUERY, cann_root])
        q = run(["bash", "--noprofile", "--norc", "-c", bash_cmd], timeout=25)
        try:
            res["runtime_probe"] = json.loads(q["out"].splitlines()[-1]) if q["rc"] == 0 and q["out"].strip() else {"rc": q["rc"], "err": q["err"][-400:]}
        except Exception as exc:
            res["runtime_probe"] = {"rc": q["rc"], "parse_err": str(exc), "err": q["err"][-300:]}

    def probe_board(m):
        b = m["board"]
        c = m["chip"]
        h_args = ["npu-smi", "info", "-t", "health", "-i", str(b)]
        p_args = ["npu-smi", "info", "-t", "proc-mem", "-i", str(b)]
        if c != 0:
            h_args += ["-c", str(c)]
            p_args += ["-c", str(c)]
        h = run(h_args, timeout=6)
        p = run(p_args, timeout=6)
        pids = [int(x) for x in re.findall(r"Process id\s*:\s*(\d+)", p["out"], re.I)]
        return {
            "board": b,
            "chip": c,
            "physical": m["physical"],
            "health_rc": h["rc"],
            "health": [ln.strip() for ln in h["out"].splitlines() if ln.strip()][:6],
            "proc_mem_rc": p["rc"],
            "proc_pids": pids,
            "proc_mem_err": p["err"].strip()[:120] if p["rc"] != 0 else "",
        }

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        res["mapped_board_probes"] = list(pool.map(probe_board, maps))

    ps = run(["ps", "-eo", "pid,user,etime,comm", "--no-headers"], timeout=5)
    procs = []
    for ln in ps["out"].splitlines():
        parts = ln.split()
        if len(parts) >= 4 and re.search(r"python|torch|msprof|deepep|tilexr|hccl|npu", parts[3], re.I):
            procs.append(ln.strip())
    res["compute_procs"] = procs[:30]

    print(json.dumps(res, ensure_ascii=True))


if __name__ == "__main__":
    main()
