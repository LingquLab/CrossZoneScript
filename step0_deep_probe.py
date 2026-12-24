#!/usr/bin/env python3
"""Generic read-only ELF symbol diff, worker endpoint discovery, and TCP/RDMA preflight."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import threading
import socket
import time
import warnings
import zipfile

warnings.simplefilter("ignore")

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


def _clean(text: str, limit: int = 800) -> str:
    s = str(text).replace("\r\n", "\n").replace("\r", "\n")
    s = CTRL_RE.sub("?", s)
    return s if len(s) <= limit else s[:limit] + "...[trunc]"


def _elf_syms_and_meta(data: bytes) -> dict:
    if len(data) < 64 or data[:4] != b"\x7fELF" or data[4] != 2:
        return {"error": "not_elf64"}
    endian = "<" if data[5] == 1 else ">"
    e_shoff = struct.unpack_from(endian + "Q", data, 40)[0]
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from(endian + "HHH", data, 58)
    str_off = struct.unpack_from(endian + "Q", data, e_shoff + e_shstrndx * e_shentsize + 24)[0]
    secs = {}
    for i in range(e_shnum):
        off = e_shoff + i * e_shentsize
        sh_name, sh_type, _flags, sh_addr, sh_offset, sh_size, sh_link, _info, _align, sh_entsize = struct.unpack_from(
            endian + "IIQQQQIIQQ", data, off
        )
        end = data.find(b"\x00", str_off + sh_name)
        name = data[str_off + sh_name : end].decode("ascii", "replace")
        secs[name] = (sh_type, sh_offset, sh_size, sh_link, sh_entsize)
    defined_syms = set()
    undef_syms = set()
    if ".dynsym" in secs and ".dynstr" in secs:
        _t, s_off, s_sz, _l, entsz = secs[".dynsym"]
        _st, str_s_off, str_s_sz, _sl, _se = secs[".dynstr"]
        dynstr = data[str_s_off : str_s_off + str_s_sz]
        step = entsz if entsz >= 24 else 24
        for pos in range(s_off, s_off + s_sz, step):
            st_name, _st_info, _st_other, st_shndx, _st_val, _st_sz = struct.unpack_from(endian + "IBBHQQ", data, pos)
            if st_name == 0:
                continue
            end = dynstr.find(b"\x00", st_name)
            sym = dynstr[st_name : end if end >= 0 else len(dynstr)].decode("ascii", "replace")
            if st_shndx == 0:
                undef_syms.add(sym)
            else:
                defined_syms.add(sym)
    comment = ""
    if ".comment" in secs:
        _t, c_off, c_sz, _l, _e = secs[".comment"]
        comment = _clean(data[c_off : c_off + min(c_sz, 200)].replace(b"\x00", b" | ").decode("ascii", "replace"), 200)
    markers = [
        "IBV_DRIVERS", "RDMAV_DRIVERS", "libhrn5", "rtGetDevicePhyIdByIndex",
        "Auto-discovered RDMA NIC", "Host NDR", "halMemRegUbSegment", "libibverbs.so.1",
        "TileXRClockSessionCreateV2", "TileXRClockSessionMeasure", "TileXRClockSessionGetTopology",
        "TileXRClockSessionDestroy", "ibv_reg_mr", "ibv_query_gid", "rdma_ndr",
        "libtilexr_clock_op", "tilexr_clock_op",
    ]
    found_markers = {m: (m.encode("ascii") in data) for m in markers}
    return {
        "size": len(data),
        "comment": comment,
        "defined_count": len(defined_syms),
        "undef_count": len(undef_syms),
        "defined": defined_syms,
        "markers": found_markers,
    }


def _compare_sos(w25: str, w26: str) -> dict:
    out = {}
    with zipfile.ZipFile(w25, "r") as z25, zipfile.ZipFile(w26, "r") as z26:
        for so in ("tilexr_straggler/lib/libtilexr-clock.so", "tilexr_straggler/lib/libtile-comm.so"):
            a = _elf_syms_and_meta(z25.read(so))
            b = _elf_syms_and_meta(z26.read(so))
            only25 = sorted(a["defined"] - b["defined"])
            only26 = sorted(b["defined"] - a["defined"])
            non_log_25 = [s[:90] for s in only25 if ("spdlog" not in s and "fmt" not in s)]
            out[so] = {
                "size25": a["size"],
                "size26": b["size"],
                "comment25": a["comment"],
                "comment26": b["comment"],
                "def25": a["defined_count"],
                "def26": b["defined_count"],
                "only_in_25_count": len(only25),
                "only_in_26_count": len(only26),
                "non_spdlog_fmt_only_25_count": len(non_log_25),
                "non_spdlog_fmt_only_25": non_log_25[:20],
                "only_in_26_sample": [s[:90] for s in only26[:15]],
                "markers_diff": {
                    k: [a["markers"][k], b["markers"][k]]
                    for k in a["markers"]
                    if a["markers"][k] != b["markers"][k]
                },
                "key_markers_26": {
                    k: b["markers"][k]
                    for k in (
                        "IBV_DRIVERS", "libhrn5", "rtGetDevicePhyIdByIndex",
                        "Host NDR", "halMemRegUbSegment", "libibverbs.so.1",
                        "TileXRClockSessionCreateV2", "ibv_reg_mr",
                    )
                },
            }
    return out


def _ssh_py(ssh_bin: str, key_path: str, host: str, port: int, user: str, code: str, marker: str, timeout: int = 45) -> dict:
    argv = [
        ssh_bin, "-F", "none", "-T", "-i", key_path, "-p", str(port),
        "-o", "StrictHostKeyChecking=no", "-o", "BatchMode=yes",
        "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
        "-o", "LogLevel=ERROR",
        f"{user}@{host}", "python3 -B -",
    ]
    try:
        p = subprocess.run(argv, input=code.encode("utf-8"), capture_output=True, timeout=timeout)
    except Exception as exc:
        return {"rc": -1, "err": _clean(exc, 250)}
    so = p.stdout.decode("utf-8", "replace").replace("\r", "")
    se = p.stderr.decode("utf-8", "replace").replace("\r", "")
    b, e = f"BEGIN_{marker}_JSON", f"END_{marker}_JSON"
    if b in so and e in so:
        try:
            return {"rc": p.returncode, "data": json.loads(so.split(b, 1)[1].split(e, 1)[0].strip()), "err": _clean(se, 200)}
        except Exception as exc:
            return {"rc": p.returncode, "err": _clean(f"json_err:{exc}", 200)}
    return {"rc": p.returncode, "err": _clean(se, 250), "tail": _clean(so[-350:], 350)}


def _build_entry_code(ws_dir: str, tcp_target_ips: list[str], tcp_port: int) -> str:
    return f"""import json, os, socket, subprocess, time
from pathlib import Path

ws_dir = {ws_dir!r}
tcp_target_ips = {tcp_target_ips!r}
tcp_port = {tcp_port!r}

def run(argv, timeout=8):
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
    except Exception as e:
        return -1, "", str(e)

out = {{
    "hostname": socket.gethostname(),
    "vc_env": {{k: os.getenv(k) for k in ("VC_WORKER_HOSTS", "MA_HOSTS", "VC_TASK_INDEX", "VC_WORKER_NUM", "MA_NUM_HOSTS", "POD_IP", "HOST_IP", "MA_JOB_NAME", "MA_JOB_START_TIME")}},
}}

for fn in ("/root/.ssh/config", "/etc/hosts", "/user/config/ranktable.json"):
    p = Path(fn)
    if p.is_file():
        out[fn] = p.read_text(encoding="utf-8", errors="replace")[:900]

# RDMA and libhrn5 info (pure Python, no bash MOTD)
ib_dir = Path("/sys/class/infiniband")
devs = sorted(d.name for d in ib_dir.iterdir()) if ib_dir.is_dir() else []
out["ib_devs"] = devs
gids = {{}}
if "hrn5_0" in devs:
    st_p = ib_dir / "hrn5_0/ports/1/state"
    out["hrn5_0_state"] = st_p.read_text().strip() if st_p.is_file() else None
    for i in range(4):
        tp = ib_dir / f"hrn5_0/ports/1/gid_attrs/types/{{i}}"
        gp = ib_dir / f"hrn5_0/ports/1/gids/{{i}}"
        try:
            tval = tp.read_text().strip() if tp.is_file() else ""
        except OSError as e:
            tval = f"ERR:{{e.errno}}"
        try:
            gval = gp.read_text().strip() if gp.is_file() else ""
        except OSError as e:
            gval = f"ERR:{{e.errno}}"
        if tval or gval:
            gids[str(i)] = f"{{tval}}|{{gval}}"
out["hrn5_0_gids"] = gids
out["etc_libibverbs_d"] = Path("/etc/libibverbs.d").exists()
hrn_libs = []
for d in ("/usr/host-lib64", "/host-lib64"):
    dp = Path(d)
    if dp.is_dir():
        for f in sorted(dp.glob("libhrn5*")):
            hrn_libs.append(str(f))
out["hrn_libs"] = hrn_libs

# Workspace listing (pure Python)
wp = Path(ws_dir)
out["ws_entries"] = sorted(p.name for p in wp.iterdir())[:30] if wp.is_dir() else None

# NPU idle check all 8 cards (pure Python)
_, smi, _ = run(["npu-smi", "info"], timeout=10)
idle_cards = []
busy_lines = []
in_proc = False
for line in smi.splitlines():
    if "Process id" in line:
        in_proc = True
        continue
    if in_proc:
        if "No running processes found in NPU" in line:
            idle_cards.append(line.strip())
        elif line.startswith("|") and not line.startswith("|==="):
            busy_lines.append(line.strip())
out["npu_idle_count"] = len(idle_cards)
out["npu_busy_lines"] = busy_lines[:10]

# Hardware / superpod clues
_, hccn_h, _ = run(["hccn_tool", "-i", "0", "-g", "-super_pod_info"], timeout=6)
_, hccn_net, _ = run(["hccn_tool", "-i", "0", "-ip", "-g"], timeout=6)
_, npu_brd, _ = run(["npu-smi", "info", "-t", "board", "-i", "0"], timeout=6)
out["hccn_super_pod"] = hccn_h[:250]
out["hccn_ip"] = hccn_net[:200]
out["npu_board_head"] = "\\n".join(npu_brd.splitlines()[:12])[:350]
_, ip_r, _ = run(["ip", "route"], timeout=5)
out["ip_route"] = ip_r[:500]

# Check hccn_tool -super_pod_id?
_, hccn_help, _ = run(["hccn_tool", "-h"], timeout=5)
out["hccn_sp_flags"] = [ln.strip() for ln in hccn_help.splitlines() if "pod" in ln.lower() or "topo" in ln.lower() or "eid" in ln.lower()][:10]

# Check TCP reachability to worker-1 if VC_WORKER_HOSTS present
out["ssh_2222_probe"] = {{}}
vch = os.getenv("VC_WORKER_HOSTS", "")
hosts = [h.strip() for h in vch.split(",") if h.strip()]
for h in hosts[:4]:
    t0 = time.time()
    try:
        ip = socket.gethostbyname(h)
        s = socket.create_connection((ip, 2222), timeout=3)
        banner = s.recv(64).decode("ascii", "replace").strip()
        s.close()
        out["ssh_2222_probe"][h] = {{"ip": ip, "ok": True, "banner": banner[:40]}}
    except Exception as e:
        out["ssh_2222_probe"][h] = {{"ok": False, "err": str(e)[:80]}}

# Outbound TCP test to nb_ips on tcp_port (if requested)
if tcp_target_ips and tcp_port:
    out["tcp_to_target"] = {{}}
    for tip in tcp_target_ips:
        try:
            s = socket.create_connection((tip, tcp_port), timeout=4)
            s.sendall(b"PING")
            rep = s.recv(16)
            s.close()
            out["tcp_to_target"][tip] = {{"ok": True, "reply": rep.decode("ascii", "replace")}}
        except Exception as e:
            out["tcp_to_target"][tip] = {{"ok": False, "err": str(e)[:80]}}

print("BEGIN_W0_JSON")
print(json.dumps(out, ensure_ascii=True, separators=(",", ":")))
print("END_W0_JSON")
"""


def _build_nb_code(bind_ip: str, tcp_port: int, reverse_ips: list[str], listen_sec: int, check_dirs: list[str]) -> str:
    return f"""import json, os, socket, subprocess, threading, time
from pathlib import Path

bind_ip = {bind_ip!r}
tcp_port = {tcp_port!r}
reverse_ips = {reverse_ips!r}
listen_sec = {listen_sec!r}
check_dirs = {check_dirs!r}

def run(argv, timeout=10):
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
    except Exception as e:
        return -1, "", str(e)

out = {{"hostname": socket.gethostname()}}
_, smi, _ = run(["npu-smi", "info"], timeout=10)
idle_ids = []
busy_lines = []
in_proc = False
for line in smi.splitlines():
    if "Process id" in line:
        in_proc = True
        continue
    if in_proc:
        if "No running processes found in NPU" in line:
            idle_ids.append(line.strip().split("NPU")[-1].strip().rstrip("|").strip())
        elif line.startswith("|") and not line.startswith("|==="):
            busy_lines.append(line.strip())
out["npu_idle_ids"] = idle_ids
out["npu_busy_lines"] = busy_lines[:10]
out["npu_raw_procs"] = "\\n".join([ln for ln in smi.splitlines() if "No running" in ln or "python" in ln.lower() or "PID" in ln])[:1200]

ib_dir = Path("/sys/class/infiniband")
gids = {{}}
for i in range(4):
    tp = ib_dir / f"hrn5_0/ports/1/gid_attrs/types/{{i}}"
    gp = ib_dir / f"hrn5_0/ports/1/gids/{{i}}"
    try:
        tval = tp.read_text().strip() if tp.is_file() else ""
    except OSError as e:
        tval = f"ERR:{{e.errno}}"
    try:
        gval = gp.read_text().strip() if gp.is_file() else ""
    except OSError as e:
        gval = f"ERR:{{e.errno}}"
    if tval or gval:
        gids[str(i)] = f"{{tval}}|{{gval}}"
out["hrn5_0_gids"] = gids
_, hccn_h, _ = run(["hccn_tool", "-i", "0", "-g", "-super_pod_info"], timeout=6)
out["hccn_super_pod"] = hccn_h[:250]
_, ip_r, _ = run(["ip", "route"], timeout=5)
out["ip_route"] = ip_r[:400]
out["ws_check"] = {{p: Path(p).is_dir() for p in check_dirs}}

# Optional short-lived TCP echo server for cross-SP reachability test
if bind_ip and tcp_port and listen_sec > 0:
    accepted = []
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((bind_ip, tcp_port))
    srv.listen(4)
    srv.settimeout(1.0)
    deadline = time.time() + listen_sec
    while time.time() < deadline:
        try:
            conn, addr = srv.accept()
            data = conn.recv(16)
            conn.sendall(b"PONG:" + data)
            conn.close()
            accepted.append(f"{{addr[0]}}:{{addr[1]}}")
        except socket.timeout:
            continue
        except Exception as e:
            accepted.append(f"err:{{e}}")
            break
    srv.close()
    out["tcp_echo_accepted"] = accepted

if reverse_ips and tcp_port:
    out["tcp_rev"] = {{}}
    for rip in reverse_ips:
        try:
            s = socket.create_connection((rip, tcp_port), timeout=3)
            s.close()
            out["tcp_rev"][rip] = "OPEN"
        except Exception as e:
            out["tcp_rev"][rip] = str(e)[:80]

print("BEGIN_NB_JSON")
print(json.dumps(out, ensure_ascii=True, separators=(",", ":")))
print("END_NB_JSON")
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
        if not Path(ssh_bin).is_file():
            ssh_bin = shutil.which("ssh") or ssh_bin
        result: dict = {}
        if args.get("wheel_025") and args.get("wheel_026"):
            result["so_sym_diff"] = _compare_sos(args["wheel_025"], args["wheel_026"])

        tcp_port = int(args.get("tcp_port", 0) or 0)
        nb_ips = args.get("nb_test_ips", [])
        nb_bind = args.get("nb_bind_ip", "")

        nb_check_dirs = args.get("nb_check_dirs", [])
        nb_box: dict = {}
        if args.get("nb_port") and nb_bind and tcp_port:
            def run_nb():
                nb_box["res"] = _ssh_py(
                    ssh_bin, args["key_path"], args["entry_host"], int(args["nb_port"]),
                    args.get("nb_user", "ma-user"),
                    _build_nb_code(nb_bind, tcp_port, [], 15, nb_check_dirs),
                    "NB", timeout=35,
                )
            t = threading.Thread(target=run_nb, daemon=True)
            t.start()
            time.sleep(2.5)
            result["entry"] = _ssh_py(
                ssh_bin, args["key_path"], args["entry_host"], int(args["entry_port"]),
                args.get("entry_user", "root"),
                _build_entry_code(args.get("ws_dir", ""), nb_ips, tcp_port),
                "W0", timeout=45,
            )
            t.join(timeout=25)
            result["nb"] = nb_box.get("res", {"rc": -1, "err": "nb_thread_timeout"})
        else:
            if args.get("entry_port"):
                result["entry"] = _ssh_py(
                    ssh_bin, args["key_path"], args["entry_host"], int(args["entry_port"]),
                    args.get("entry_user", "root"),
                    _build_entry_code(args.get("ws_dir", ""), [], 0),
                    "W0", timeout=45,
                )
            if args.get("nb_port"):
                result["nb"] = _ssh_py(
                    ssh_bin, args["key_path"], args["entry_host"], int(args["nb_port"]),
                    args.get("nb_user", "ma-user"),
                    _build_nb_code("", 0, [], 0, nb_check_dirs),
                    "NB", timeout=30,
                )

        sys.stdout.write(json.dumps(result, ensure_ascii=True, separators=(",", ":")) + "\n")
        return 0
    except Exception as exc:
        sys.stderr.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}, ensure_ascii=True) + "\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
