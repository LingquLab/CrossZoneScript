#!/usr/bin/env python3
"""Generic read-only superpod identity & L2/L3/TCP cross-superpod deep probe."""

from __future__ import annotations

import argparse
import concurrent.futures
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import warnings

warnings.simplefilter("ignore")

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

DEEP_PY = r'''import glob, json, os, re, subprocess, sys
from pathlib import Path

def sh(cmd, timeout=8):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return {"rc": p.returncode, "out": (p.stdout or "").replace("\r", "").strip()[:500], "err": (p.stderr or "").replace("\r", "").strip()[:300]}
    except Exception as exc:
        return {"rc": -1, "out": "", "err": str(exc)[:200]}

out = {
    "host": os.uname().nodename,
    "ib_perms": sh(["ls", "-ld", "/dev/infiniband/uverbs0", "/dev/infiniband/rdma_cm"]),
    "hccn_sp": sh(["/usr/local/Ascend/driver/tools/hccn_tool", "-g", "-super_pod_info"]),
    "hccn_ip0": sh(["/usr/local/Ascend/driver/tools/hccn_tool", "-i", "0", "-ip", "-g"]),
    "hccn_lldp0": sh(["/usr/local/Ascend/driver/tools/hccn_tool", "-i", "0", "-lldp", "-g"]),
    "npu_help_t": sh(["npu-smi", "info", "-h"]),
    "npu_sp_id": sh(["npu-smi", "info", "-t", "sp-info", "-i", "0"]),
    "npu_board_full": sh(["npu-smi", "info", "-t", "board", "-i", "0"]),
    "npu_hccs0": sh(["npu-smi", "info", "-t", "hccs", "-i", "0"]),
    "npu_m": sh(["npu-smi", "info", "-m"]),
    "work_df": sh(["df", "-h", "/home/ma-user/work", "/tmp"]),
    "work_ls": sorted(os.listdir("/home/ma-user/work"))[:20] if os.path.isdir("/home/ma-user/work") else [],
    "etc_hccn": Path("/etc/hccn.conf").read_text(errors="replace")[:300] if os.path.isfile("/etc/hccn.conf") else None,
    "ascend_files": sorted(os.path.basename(p) for p in glob.glob("/etc/*ascend*") + glob.glob("/etc/*hccn*") + glob.glob("/etc/*super*"))[:16],
    "ps_npu": sh(["bash", "-c", "ps -eo pid,user,etime,comm,args | grep -E 'python|torchrun' | grep -v grep | head -n 6"]),
    "ip_neigh_head": sh(["bash", "-c", "ip neigh show | head -n 12"]),
}

# Read tilexr_straggler._topology if installed (never imports torch_npu)
topo_src_head = None
try:
    import importlib.util
    spec = importlib.util.find_spec("tilexr_straggler._topology")
    if spec and spec.origin:
        txt = Path(spec.origin).read_text(encoding="utf-8", errors="replace")
        topo_src_head = txt[:3200]
except Exception as exc:
    topo_src_head = f"err:{exc}"
out["topology_py_head"] = topo_src_head

# Also run ping -c 1 -t 1 (TTL=1) and traceroute/tracepath to peer IPs if passed
peers = json.loads(sys.argv[1]) if len(sys.argv) > 1 else {}
net_probe = {}
for lbl, ip in peers.items():
    if not ip:
        continue
    ttl1 = sh(["ping", "-c", "1", "-t", "1", "-W", "2", ip], timeout=5)
    tp = sh(["tracepath", "-n", "-m", "5", ip], timeout=8) if Path("/usr/bin/tracepath").is_file() or Path("/usr/sbin/tracepath").is_file() else {"rc": -2, "out": "", "err": "no_tracepath"}
    net_probe[lbl] = {"ttl1": ttl1, "tracepath": tp}
out["net_probe"] = net_probe

# Check NIC PCI addresses & ens0f0-3 / ens1f0-3 MACs
nic_info = {}
for nm in ("ens0f0", "ens0f1", "ens1f0", "eth0"):
    p = Path(f"/sys/class/net/{nm}")
    if p.exists():
        nic_info[nm] = {
            "mac": (p / "address").read_text().strip() if (p / "address").is_file() else "",
            "dev_link": os.path.basename(os.readlink(p / "device")) if (p / "device").is_symlink() else "",
        }
out["nic_info"] = nic_info

print("BDP")
print(json.dumps(out))
print("EDP")
'''


def _clean(text: object, limit: int = 600) -> str:
    s = str(text).replace("\r\n", "\n").replace("\r", "\n")
    s = CTRL_RE.sub("?", s)
    return s if len(s) <= limit else s[:limit] + "...[trunc]"


def _ssh_run(ssh_bin: str, key_path: str, host: str, port: int, user: str, remote_cmd: str, stdin_bytes: bytes, timeout: int = 45):
    cmd = [
        ssh_bin, "-F", "none", "-T", "-i", key_path, "-p", str(port),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
        "-o", "LogLevel=ERROR", f"{user}@{host}", remote_cmd,
    ]
    return subprocess.run(cmd, input=stdin_bytes, capture_output=True, timeout=timeout, creationflags=NO_WIN)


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
        targets = args["targets"]  # [{name, port, user, peers: {label: ip}}]

        def run_one(t):
            p_arg = json.dumps(t.get("peers") or {})
            r = _ssh_run(ssh_bin, key_path, host, int(t["port"]), t["user"], f"python3 -B - '{p_arg}'", DEEP_PY.encode("utf-8"), timeout=60)
            so = r.stdout.decode("utf-8", "replace").replace("\r", "")
            if "BDP\n" in so and "EDP" in so:
                return t["name"], {"ok": True, **json.loads(so.split("BDP\n", 1)[1].split("EDP", 1)[0].strip())}
            return t["name"], {"ok": False, "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-300:], 300)}

        out = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(targets)) as ex:
            for k, v in ex.map(run_one, targets):
                out[k] = v

        # Quick ephemeral TCP connect test: cand listens on 0.0.0.0:0 for 8s, peer connects to both eth0 & ens0
        tcp_test = {}
        cand = args.get("tcp_listener")
        peer = args.get("tcp_client")
        if cand and peer:
            srv_py = (
                "import json, socket\n"
                "s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)\n"
                "s.bind(('0.0.0.0', 0)); s.listen(4); s.settimeout(12)\n"
                "port = s.getsockname()[1]\n"
                "print(f'PORT={port}', flush=True)\n"
                "hits = []\n"
                "for _ in range(2):\n"
                "  try:\n"
                "    c, addr = s.accept(); hits.append(addr[0]); c.sendall(b'TXR_OK'); c.close()\n"
                "  except Exception as e:\n"
                "    hits.append(f'err:{type(e).__name__}')\n"
                "s.close()\n"
                "print('BSRV'); print(json.dumps({'port': port, 'hits': hits})); print('ESRV')\n"
            )
            srv_cmd = [
                ssh_bin, "-F", "none", "-T", "-i", key_path, "-p", str(int(cand["port"])),
                "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
                "-o", "LogLevel=ERROR", f"{cand['user']}@{host}", "python3 -B -",
            ]
            srv_proc = subprocess.Popen(srv_cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, creationflags=NO_WIN)
            srv_proc.stdin.write(srv_py)
            srv_proc.stdin.close()
            port = None
            seen_lines = []
            import time
            t0 = time.monotonic()
            while time.monotonic() - t0 < 12:
                ln = srv_proc.stdout.readline()
                if not ln:
                    break
                seen_lines.append(ln.strip())
                if ln.startswith("PORT="):
                    port = int(ln.split("=", 1)[1].strip())
                    break
            cli_res = {}
            if port:
                cli_py = (
                    "import json, socket, sys, time\n"
                    "port = int(sys.argv[1]); ips = json.loads(sys.argv[2]); res = {}\n"
                    "for lbl, ip in ips.items():\n"
                    "  t0 = time.monotonic()\n"
                    "  try:\n"
                    "    c = socket.create_connection((ip, port), timeout=3)\n"
                    "    data = c.recv(16).decode('ascii','replace'); c.close()\n"
                    "    res[lbl] = {'ok': data == 'TXR_OK', 'rtt_ms': round((time.monotonic()-t0)*1000, 3), 'data': data}\n"
                    "  except Exception as e:\n"
                    "    res[lbl] = {'ok': False, 'err': f'{type(e).__name__}:{e}'}\n"
                    "print('BCLI'); print(json.dumps(res)); print('ECLI')\n"
                )
                ips_arg = json.dumps(cand["ips"])
                cr = _ssh_run(ssh_bin, key_path, host, int(peer["port"]), peer["user"], f"python3 -B - {port} '{ips_arg}'", cli_py.encode("utf-8"), timeout=25)
                cso = cr.stdout.decode("utf-8", "replace").replace("\r", "")
                if "BCLI\n" in cso and "ECLI" in cso:
                    cli_res = json.loads(cso.split("BCLI\n", 1)[1].split("ECLI", 1)[0].strip())
                else:
                    cli_res = {"rc": cr.returncode, "tail": _clean(cso[-200:], 200)}
            rest_so, _rest_se = srv_proc.communicate(timeout=15)
            srv_info = {}
            full_so = ("\n".join(seen_lines) + "\n" + (rest_so or "")).replace("\r", "")
            if "BSRV\n" in full_so and "ESRV" in full_so:
                srv_info = json.loads(full_so.split("BSRV\n", 1)[1].split("ESRV", 1)[0].strip())
            tcp_test = {"port": port, "server": srv_info, "client": cli_res}

        sys.stdout.write(json.dumps({"nodes": out, "tcp_test": tcp_test}, ensure_ascii=True) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
