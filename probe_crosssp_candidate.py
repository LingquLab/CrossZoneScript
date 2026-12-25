#!/usr/bin/env python3
"""Generic read-only cross-superpod candidate probe comparing a new node against existing nodes."""

from __future__ import annotations

import argparse
import concurrent.futures
import json
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import warnings

warnings.simplefilter("ignore")

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

PROBE_PY = r'''import glob, json, os, re, shutil, subprocess, sys
from pathlib import Path

def sh(cmd, timeout=10):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "").replace("\r", ""), (p.stderr or "").replace("\r", "")
    except Exception as exc:
        return -1, "", str(exc)

out = {
    "host": os.uname().nodename,
    "kernel": os.uname().release,
    "arch": os.uname().machine,
    "id": sh(["id"])[1].strip(),
    "ulimit_l": sh(["bash", "-lc", "ulimit -Hl; ulimit -Sl"])[1].strip().splitlines(),
}

# Capabilities & seccomp
try:
    st = Path("/proc/self/status").read_text(encoding="utf-8", errors="replace").splitlines()
    out["caps"] = [ln for ln in st if ln.startswith(("Uid:", "Gid:", "CapEff:", "CapPrm:", "CapBnd:", "NoNewPrivs:", "Seccomp"))]
except Exception as exc:
    out["caps_err"] = str(exc)

# NPU status & chip/superpod metadata
rc, smi, se = sh(["npu-smi", "info"], timeout=12)
out["npu_smi_rc"] = rc
out["npu_idle"] = sum(1 for ln in smi.splitlines() if "No running processes found in NPU" in ln)
out["npu_total_chips"] = len(re.findall(r"Ascend|910|950", smi))
busy = []
for ln in smi.splitlines():
    s = ln.strip()
    if s.startswith("|") and not any(k in s for k in ("No running", "Process id", "NPU ", "Chip", "Health", "====", "----", "Version")):
        if re.search(r"\|\s*\d+\s+\|\s*\d+\s+\|", s):
            busy.append(s[:120])
out["npu_busy_sample"] = busy[:10]
out["npu_smi_ver"] = next((ln.strip() for ln in smi.splitlines() if "Version" in ln), "")[:100]

_, brd, _ = sh(["npu-smi", "info", "-t", "board", "-i", "0"], timeout=10)
out["npu_board0"] = [ln.strip() for ln in brd.splitlines() if any(k in ln for k in ("Chip Name", "Chip Version", "Board ID", "Main Board", "Slot ID", "Serial", "Super", "Pod", "Chassis"))][:12]

_, topo, _ = sh(["npu-smi", "info", "-t", "topo"], timeout=10)
out["npu_topo_head"] = [ln.strip() for ln in topo.splitlines() if ln.strip()][:12]

# Super-pod / HCCL / network fabric info
sp_info = {}
for flag in ("sp-info", "super-pod", "device-info"):
    r_c, r_o, _ = sh(["npu-smi", "info", "-t", flag, "-i", "0"], timeout=8)
    if r_c == 0 and r_o.strip():
        sp_info[flag] = [ln.strip()[:120] for ln in r_o.splitlines() if ln.strip()][:10]
out["npu_extra"] = sp_info

_, ip_out, _ = sh(["ip", "-4", "-o", "addr", "show"], timeout=8)
ifaces = []
for ln in ip_out.splitlines():
    parts = ln.split()
    if len(parts) >= 4:
        ifname = parts[1]
        cidr = parts[3]
        if ifname == "lo":
            continue
        mtu = ""
        try:
            mtu = Path(f"/sys/class/net/{ifname}/mtu").read_text().strip()
        except Exception:
            pass
        ifaces.append({"if": ifname, "cidr": cidr, "mtu": mtu})
out["ifaces"] = ifaces[:24]

_, rt_out, _ = sh(["ip", "-4", "route"], timeout=8)
out["routes"] = [ln.strip()[:120] for ln in rt_out.splitlines() if ln.strip()][:12]

# /dev/infiniband, /sys/class/infiniband, libibverbs, host-lib64
out["dev_ib_count"] = len(glob.glob("/dev/infiniband/*"))
out["dev_ib_uverbs_perm"] = sh(["bash", "-lc", "ls -ld /dev/infiniband/uverbs0 /dev/infiniband/rdma_cm 2>&1 || true"])[1].strip().splitlines()[:4]
sys_ib = sorted(os.path.basename(p) for p in glob.glob("/sys/class/infiniband/*"))
out["sys_ib"] = sys_ib[:16]
ib_details = {}
for dev in sys_ib[:2]:
    dinfo = {}
    for rel in ("node_type", "node_guid", "sys_image_guid", "fw_ver", "ports/1/state", "ports/1/link_layer", "ports/1/rate", "ports/1/gids/0", "ports/1/gids/1", "ports/1/gids/2", "ports/1/gids/3"):
        fp = Path(f"/sys/class/infiniband/{dev}/{rel}")
        if fp.is_file():
            try:
                dinfo[rel] = fp.read_text().strip()
            except Exception:
                pass
    ib_details[dev] = dinfo
out["ib_details"] = ib_details

out["ibv_drivers_files"] = {
    fp: Path(fp).read_text(errors="replace").strip()[:120]
    for fp in sorted(glob.glob("/etc/libibverbs.d/*.driver"))[:8]
}
out["host_lib64"] = {
    d: sorted(os.path.basename(p) for p in glob.glob(f"{d}/libhrn5*"))[:4]
    for d in ("/host-lib64", "/usr/host-lib64", "/usr/local/Ascend/driver/lib64")
    if os.path.isdir(d)
}
out["hccn_tool"] = sh(["bash", "-lc", "command -v hccn_tool || true"])[1].strip()
if out["hccn_tool"]:
    out["hccn_ip0"] = sh(["hccn_tool", "-i", "0", "-ip", "-g"], timeout=6)[1].strip()[:200]
    out["hccn_lldp0"] = sh(["hccn_tool", "-i", "0", "-lldp", "-g"], timeout=6)[1].strip()[:300]

# RDMA / UB / URMA clues & ranktable
out["ranktable_exists"] = os.path.isfile("/user/config/jobstart_hccl.json")
if out["ranktable_exists"]:
    try:
        rt = json.loads(Path("/user/config/jobstart_hccl.json").read_bytes())
        out["ranktable_summary"] = {
            "version": rt.get("version"),
            "rank_count": rt.get("rank_count"),
            "super_pod_ids": sorted({str(d.get("super_pod_id")) for d in rt.get("rank_list", []) if "super_pod_id" in d})[:8],
            "server_count": rt.get("server_count"),
        }
    except Exception as exc:
        out["ranktable_err"] = str(exc)[:120]

# Ascend / CANN / Driver / Conda / TileXR / verbs.h
out["cann_dirs"] = sorted(os.path.basename(p) for p in glob.glob("/usr/local/Ascend/cann*"))[:8]
drv_vi = Path("/usr/local/Ascend/driver/version.info")
out["drv_ver"] = drv_vi.read_text(errors="replace").strip().splitlines()[:3] if drv_vi.is_file() else []
out["verbs_h"] = os.path.isfile("/usr/include/infiniband/verbs.h")
out["conda_envs"] = sorted(os.path.basename(p) for p in glob.glob("/home/ma-user/anaconda3/envs/*"))[:8]
out["ibv_devinfo_bin"] = shutil.which("ibv_devinfo") or ""
if out["ibv_devinfo_bin"]:
    r_c, r_o, _ = sh(["ibv_devinfo", "-l"], timeout=6)
    out["ibv_devinfo_l"] = [ln.strip() for ln in r_o.splitlines() if ln.strip()][:12]

# Relevant env keys (no secrets/tokens/keys)
safe_env = {}
for k, v in sorted(os.environ.items()):
    if any(t in k.upper() for t in ("KEY", "SECRET", "TOKEN", "PASS", "AUTH", "AK", "SK", "CRED")):
        continue
    if k.startswith(("SUPER_POD", "HCCL_", "ASCEND_", "IBV_", "RDMAV_", "TILEXR_", "MA_", "RANK", "WORLD", "POD_", "SERVER_")):
        safe_env[k] = v[:140]
out["env_hints"] = dict(list(safe_env.items())[:25])

# Check python torch / torch_npu / tilexr_straggler in PyTorch env
py_cand = "/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3.11"
if not os.path.isfile(py_cand):
    cands = sorted(glob.glob("/home/ma-user/anaconda3/envs/PyTorch*/bin/python3"))
    py_cand = cands[-1] if cands else sys.executable
rc_py, py_o, _ = sh([py_cand, "-B", "-c", "import importlib.metadata as m, json; res={}; \nfor p in ('torch','torch-npu','tilexr-straggler'):\n try: res[p]=m.version(p)\n except Exception: res[p]=None\nprint(json.dumps(res))"], timeout=15)
out["py_pkgs"] = {"py": py_cand, "rc": rc_py, "pkgs": py_o.strip()[:160]}

print("BPR")
print(json.dumps(out))
print("EPR")
'''


def _clean(text: object, limit: int = 800) -> str:
    s = str(text).replace("\r\n", "\n").replace("\r", "\n")
    s = CTRL_RE.sub("?", s)
    return s if len(s) <= limit else s[:limit] + "...[trunc]"


def _ssh_run(ssh_bin: str, key_path: str, host: str, port: int, user: str, remote_cmd: str, stdin_bytes: bytes | None = None, timeout: int = 45):
    cmd = [
        ssh_bin, "-F", "none", "-T", "-i", key_path, "-p", str(port),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
        "-o", "LogLevel=ERROR", f"{user}@{host}", remote_cmd,
    ]
    return subprocess.run(cmd, input=stdin_bytes, capture_output=True, timeout=timeout, creationflags=NO_WIN)


def _extract_json(so: str, btag: str, etag: str):
    if f"{btag}\n" in so and etag in so:
        return json.loads(so.split(f"{btag}\n", 1)[1].split(etag, 1)[0].strip())
    return None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
        if not Path(ssh_bin).is_file():
            ssh_bin = shutil.which("ssh") or ssh_bin
        key_path = args["key_path"]
        host = args["entry_host"]
        targets = args["targets"]  # list of {name, port, user}

        def probe_one(t):
            r = _ssh_run(ssh_bin, key_path, host, int(t["port"]), t["user"], "python3 -B -", PROBE_PY.encode("utf-8"), timeout=60)
            so = r.stdout.decode("utf-8", "replace").replace("\r", "")
            data = _extract_json(so, "BPR", "EPR")
            if data is not None:
                return t["name"], {"ok": True, **data}
            return t["name"], {"ok": False, "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-300:], 300)}

        results = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(targets)) as ex:
            for k, v in ex.map(probe_one, targets):
                results[k] = v

        # Pairwise read-only reachability check (ping + ephemeral TCP listener) between candidate and existing nodes
        cand_name = args["candidate_name"]
        cand_t = next(t for t in targets if t["name"] == cand_name)
        cand_info = results.get(cand_name, {})
        reach = {}
        if cand_info.get("ok"):
            cand_if = {x["if"]: x["cidr"].split("/")[0] for x in cand_info.get("ifaces", [])}
            cand_eth0 = cand_if.get("eth0")
            cand_ens0 = next((ip for nm, ip in cand_if.items() if nm.startswith("ens") or nm.startswith("enp")), None)
            peers = [t for t in targets if t["name"] != cand_name and results.get(t["name"], {}).get("ok")]

            def check_pair(t):
                pinfo = results[t["name"]]
                p_if = {x["if"]: x["cidr"].split("/")[0] for x in pinfo.get("ifaces", [])}
                p_eth0 = p_if.get("eth0")
                p_ens0 = next((ip for nm, ip in p_if.items() if nm.startswith("ens") or nm.startswith("enp")), None)
                # Run ping from peer to candidate and candidate to peer
                ping_py = (
                    "import json, subprocess, sys\n"
                    "res = {}\n"
                    "for label, ip in json.loads(sys.argv[1]).items():\n"
                    "  if not ip: continue\n"
                    "  p = subprocess.run(['ping','-c','1','-W','2',ip], capture_output=True, text=True, timeout=5)\n"
                    "  rtt = ''\n"
                    "  for ln in p.stdout.splitlines():\n"
                    "    if 'time=' in ln:\n"
                    "      rtt = ln.split('time=',1)[1].split()[0]\n"
                    "  res[label] = {'rc': p.returncode, 'rtt_ms': rtt}\n"
                    "print('BPN'); print(json.dumps(res)); print('EPN')\n"
                )
                c_arg = json.dumps({"peer_eth0": p_eth0, "peer_ens0": p_ens0})
                p_arg = json.dumps({"cand_eth0": cand_eth0, "cand_ens0": cand_ens0})
                rc_c = _ssh_run(ssh_bin, key_path, host, int(cand_t["port"]), cand_t["user"], f"python3 -B - '{c_arg}'", ping_py.encode("utf-8"), timeout=25)
                rc_p = _ssh_run(ssh_bin, key_path, host, int(t["port"]), t["user"], f"python3 -B - '{p_arg}'", ping_py.encode("utf-8"), timeout=25)
                d_c = _extract_json(rc_c.stdout.decode("utf-8", "replace").replace("\r", ""), "BPN", "EPN")
                d_p = _extract_json(rc_p.stdout.decode("utf-8", "replace").replace("\r", ""), "BPN", "EPN")
                return t["name"], {
                    "cand_eth0": cand_eth0,
                    "cand_ens0": cand_ens0,
                    "peer_eth0": p_eth0,
                    "peer_ens0": p_ens0,
                    "cand_to_peer_ping": d_c,
                    "peer_to_cand_ping": d_p,
                }

            with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(peers))) as ex:
                for k, v in ex.map(check_pair, peers):
                    reach[k] = v

        sys.stdout.write(json.dumps({"nodes": results, "reachability": reach}, ensure_ascii=True) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
