#!/usr/bin/env python3
"""Generic read-only ELF wheel audit and cluster topology probe."""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import warnings
import zipfile

warnings.simplefilter("ignore")

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


def _clean(text: str, limit: int = 800) -> str:
    s = str(text).replace("\r\n", "\n").replace("\r", "\n")
    s = CTRL_RE.sub("?", s)
    return s if len(s) <= limit else s[:limit] + "...[trunc]"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1048576), b""):
            h.update(chunk)
    return h.hexdigest()


def _parse_elf64(data: bytes) -> dict:
    if len(data) < 64 or data[:4] != b"\x7fELF" or data[4] != 2:
        return {"error": "not_elf64"}
    endian = "<" if data[5] == 1 else ">"
    e_machine = struct.unpack_from(endian + "H", data, 18)[0]
    e_shoff = struct.unpack_from(endian + "Q", data, 40)[0]
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from(endian + "HHH", data, 58)
    secs = []
    str_off = struct.unpack_from(endian + "Q", data, e_shoff + e_shstrndx * e_shentsize + 24)[0]
    sec_meta = {}
    for i in range(e_shnum):
        off = e_shoff + i * e_shentsize
        sh_name, sh_type, _flags, sh_addr, sh_offset, sh_size, sh_link = struct.unpack_from(
            endian + "IIQQQQI", data, off
        )
        end = data.find(b"\x00", str_off + sh_name)
        name = data[str_off + sh_name : end].decode("ascii", "replace")
        secs.append((name, sh_size))
        sec_meta[name] = (sh_type, sh_addr, sh_offset, sh_size, sh_link)
    by_name = dict(secs)
    rpaths, runpaths, needed = [], [], []
    if ".dynamic" in sec_meta and ".dynstr" in sec_meta:
        _dt, _da, d_off, d_sz, _dl = sec_meta[".dynamic"]
        _st, _sa, s_off, s_sz, _sl = sec_meta[".dynstr"]
        dynstr = data[s_off : s_off + s_sz]

        def _cstr(idx: int) -> str:
            end = dynstr.find(b"\x00", idx)
            return dynstr[idx : end if end >= 0 else len(dynstr)].decode("ascii", "replace")

        for pos in range(d_off, d_off + d_sz, 16):
            tag, val = struct.unpack_from(endian + "qQ", data, pos)
            if tag == 0:
                break
            if tag == 15:
                rpaths.append(_cstr(val))
            elif tag == 29:
                runpaths.append(_cstr(val))
            elif tag == 1:
                needed.append(_cstr(val))
    return {
        "machine": e_machine,
        "size": len(data),
        "text": by_name.get(".text", 0),
        "rodata": by_name.get(".rodata", 0),
        "data": by_name.get(".data", 0),
        "dynsym": by_name.get(".dynsym", 0),
        "dynstr": by_name.get(".dynstr", 0),
        "symtab": by_name.get(".symtab", 0),
        "strtab": by_name.get(".strtab", 0),
        "eh_frame": by_name.get(".eh_frame", 0),
        "debug": sum(sz for n, sz in secs if n.startswith(".debug")),
        "rpath": rpaths,
        "runpath": runpaths,
        "needed": needed,
        "top8": sorted(secs, key=lambda x: -x[1])[:8],
    }


def _audit_wheels(w25_path: str | None, w26_path: str | None) -> dict:
    out: dict = {}
    if w26_path:
        p26 = Path(w26_path)
        if p26.is_file():
            so_audit = {}
            with zipfile.ZipFile(p26, "r") as zf:
                names = sorted(zf.namelist())
                for name in names:
                    if name.endswith(".so"):
                        info = _parse_elf64(zf.read(name))
                        rp = ":".join(info.get("rpath", []) + info.get("runpath", []))
                        so_audit[name] = {
                            "machine": info.get("machine"),
                            "size": info.get("size"),
                            "rpath": info.get("rpath"),
                            "runpath": info.get("runpath"),
                            "has_origin": "$ORIGIN" in rp,
                            "has_devlib": "devlib" in rp.lower(),
                            "needed": info.get("needed"),
                        }
            out["v026_audit"] = {
                "size": p26.stat().st_size,
                "sha256": _sha256(p26),
                "entry_count": len(names),
                "has_host_tcp": any("_host_tcp" in n for n in names),
                "so_audit": so_audit,
            }
    if w25_path and w26_path:
        p25, p26 = Path(w25_path), Path(w26_path)
        if p25.is_file() and p26.is_file():
            cmp_sos = {}
            with zipfile.ZipFile(p25, "r") as z25, zipfile.ZipFile(p26, "r") as z26:
                for name in sorted(set(z25.namelist()) & set(z26.namelist())):
                    if name.endswith(".so"):
                        e25 = _parse_elf64(z25.read(name))
                        e26 = _parse_elf64(z26.read(name))
                        if e25.get("size") != e26.get("size"):
                            cmp_sos[name] = {
                                "v025": {k: e25.get(k) for k in ("size", "text", "rodata", "symtab", "strtab", "debug", "eh_frame", "top8")},
                                "v026": {k: e26.get(k) for k in ("size", "text", "rodata", "symtab", "strtab", "debug", "eh_frame", "top8")},
                            }
            out["so_section_diff"] = cmp_sos
    return out


def _ssh_python(
    ssh_bin: str,
    key_path: str,
    host: str,
    port: int,
    user: str,
    script: str,
    marker: str,
    timeout: int = 55,
) -> dict:
    argv = [
        ssh_bin, "-F", "none", "-T", "-i", key_path, "-p", str(port),
        "-o", "StrictHostKeyChecking=no", "-o", "BatchMode=yes",
        "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
        "-o", "LogLevel=ERROR",
        f"{user}@{host}", "python3 -B -",
    ]
    try:
        proc = subprocess.run(argv, input=script.encode("utf-8"), capture_output=True, timeout=timeout)
    except Exception as exc:
        return {"rc": -1, "err": _clean(exc, 300)}
    stdout = proc.stdout.decode("utf-8", "replace").replace("\r", "")
    stderr = proc.stderr.decode("utf-8", "replace").replace("\r", "")
    begin, end = f"BEGIN_{marker}_JSON", f"END_{marker}_JSON"
    if begin in stdout and end in stdout:
        body = stdout.split(begin, 1)[1].split(end, 1)[0].strip()
        try:
            return {"rc": proc.returncode, "data": json.loads(body), "err": _clean(stderr, 300)}
        except Exception as exc:
            return {"rc": proc.returncode, "err": _clean(f"json_err: {exc}", 300), "tail": _clean(body, 400)}
    return {"rc": proc.returncode, "err": _clean(stderr, 300), "tail": _clean(stdout[-500:], 500)}


def _build_entry_probe(rank_table_path: str, peer_aliases: list[str], ws_dir: str) -> str:
    return f"""import concurrent.futures, json, os, re, socket, subprocess
from collections import defaultdict
from ipaddress import IPv4Address
from pathlib import Path

rank_table_path = {rank_table_path!r}
peer_aliases = {peer_aliases!r}
ws_dir = {ws_dir!r}

def run(argv, timeout=10):
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
    except Exception as e:
        return -1, "", str(e)

out = {{
    "hostname": socket.gethostname(),
    "env": {{k: os.getenv(k) for k in ("RANK_TABLE_FILE", "VC_WORKER_NUM", "SUPER_POD_ID", "ASCEND_RT_VISIBLE_DEVICES")}},
}}

rc, ip_out, _ = run(["bash", "-c", "ip -4 -o addr show up 2>/dev/null | awk '{{print $2,$4}}'"])
local_ifaces = []
local_ips = set()
for line in ip_out.splitlines():
    parts = line.strip().split()
    if len(parts) == 2 and "/" in parts[1]:
        ip = parts[1].split("/", 1)[0]
        local_ifaces.append(line.strip())
        local_ips.add(ip)
out["local_ifaces"] = local_ifaces

p = Path(rank_table_path)
if p.is_file():
    tbl = json.loads(p.read_bytes())
    out["rt_top_keys"] = sorted(tbl.keys())
    out["rt_version"] = tbl.get("version")
    out["rt_status"] = tbl.get("status")
    rl = tbl.get("rank_list", [])
    out["rank_list_len"] = len(rl)
    if rl:
        layer_sets = set()
        layer_types = defaultdict(set)
        layer_insts = defaultdict(lambda: defaultdict(list))
        workers = {{}}
        sample_alt = None
        first_l1 = None
        for d in rl:
            rid = int(str(d["rank_id"]))
            lvls = {{int(str(x["net_layer"])): x for x in d["level_list"]}}
            layer_sets.add(tuple(sorted(lvls.keys())))
            for k, v in lvls.items():
                layer_types[str(k)].add(str(v.get("net_type")))
                layer_insts[str(k)][str(v.get("net_instance_id"))].append(rid)
            l1_id = str(lvls[1]["net_instance_id"]) if 1 in lvls else None
            if first_l1 is None:
                first_l1 = l1_id
            elif sample_alt is None and l1_id != first_l1:
                sample_alt = rid
            if rid % 8 == 0:
                v4s = sorted({{
                    str(IPv4Address(it["addr"]))
                    for lv in lvls.values()
                    for it in lv.get("rank_addr_list", [])
                    if it.get("addr_type") == "IPV4"
                }})
                workers[str(rid)] = {{
                    "l0": str(lvls[0]["net_instance_id"]) if 0 in lvls else None,
                    "l1": l1_id,
                    "l2": str(lvls[2]["net_instance_id"]) if 2 in lvls else None,
                    "l3": str(lvls[3]["net_instance_id"]) if 3 in lvls else None,
                    "ips": v4s,
                }}
            if rid == 0:
                ips0 = {{
                    str(IPv4Address(it["addr"]))
                    for lv in lvls.values()
                    for it in lv.get("rank_addr_list", [])
                    if it.get("addr_type") == "IPV4"
                }}
                out["rank0_ips"] = sorted(ips0)
                out["rank0_local_ip_matches"] = sorted(ips0 & local_ips)
                out["rank0_level_types"] = [
                    {{"net_layer": x.get("net_layer"), "net_type": x.get("net_type"), "net_instance_id": x.get("net_instance_id"),
                      "addr_types": sorted({{it.get("addr_type") for it in x.get("rank_addr_list", [])}})}}
                    for x in d["level_list"]
                ]
        out["layer_sets"] = [list(s) for s in sorted(layer_sets)]
        out["layer_types"] = {{k: sorted(v) for k, v in layer_types.items()}}
        out["layer_summary"] = {{
            k: {{inst: [min(rids), max(rids), len(rids)] for inst, rids in sorted(insts.items())}}
            for k, insts in layer_insts.items()
        }}
        out["l1_count"] = len(layer_insts.get("1", {{}}))
        out["l0_count"] = len(layer_insts.get("0", {{}}))
        out["workers_stride8"] = workers
        out["alt_l1_sample_rank"] = sample_alt
else:
    out["rt_exists"] = False

_, hrn, _ = run(["bash", "-c", "ls /sys/class/infiniband 2>/dev/null | sort; echo ---; cat /sys/class/infiniband/hrn5_0/ports/1/state 2>&1; for i in 0 1 2 3; do t=/sys/class/infiniband/hrn5_0/ports/1/gid_attrs/types/$i; g=/sys/class/infiniband/hrn5_0/ports/1/gids/$i; [ -f $t ] && echo gid$i=$(cat $t)|$(cat $g); done; echo ---; ls -d /etc/libibverbs.d 2>&1; ls /usr/host-lib64/libhrn5* /host-lib64/libhrn5* 2>/dev/null || true"])
out["rdma_info"] = hrn[:700]

_, sp, _ = run(["bash", "-c", "hccn_tool -h 2>&1 | grep -i -E 'super|pod|topo' | head -n 10; echo ---; npu-smi info -t board -i 0 2>&1 | head -n 15; echo ---; cat /user/config/ranktable.json 2>/dev/null | head -c 200 || true"])
out["hw_info"] = sp[:600]

_, ws, _ = run(["bash", "-c", f"ls -la {{ws_dir!r}} 2>&1 | head -n 20"])
out["ws_ls"] = ws[:400]

_, sshcfg, _ = run(["bash", "-c", "grep -E '^(Host |\\s+HostName |\\s+Port )' /root/.ssh/config 2>/dev/null | head -n 60"])
out["ssh_cfg_head"] = sshcfg[:700]

def probe_peer(alias):
    cmd = (
        "hostname; "
        "ip -4 -o addr show up 2>/dev/null | awk '{{print $2,$4}}' | grep -v '^lo ' | tr '\\n' ';'; echo; "
        "npu-smi info 2>/dev/null | grep -c 'No running processes'; "
        "npu-smi info 2>/dev/null | awk '/Process id/{{f=1;next}} f && /^\\|[ ]*[0-7] /{{c++}} END{{print c+0}}'; "
        "cat /sys/class/infiniband/hrn5_0/ports/1/state 2>&1; "
        "cat /sys/class/infiniband/hrn5_0/ports/1/gids/1 2>&1"
    )
    rc, so, se = run(["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=5", "-o", "LogLevel=ERROR", alias, cmd], timeout=12)
    return alias, {{"rc": rc, "out": so[:350], "err": se[:150]}}

if peer_aliases:
    peers = {{}}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        for k, v in ex.map(probe_peer, peer_aliases):
            peers[k] = v
    out["peers"] = peers

print("BEGIN_W0_JSON")
print(json.dumps(out, ensure_ascii=True, separators=(",", ":")))
print("END_W0_JSON")
"""


def _build_nb_probe() -> str:
    return r"""import json, socket, subprocess
def run(argv, timeout=10):
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
    except Exception as e:
        return -1, "", str(e)
_, ip_out, _ = run(["bash", "-c", "ip -4 -o addr show up 2>/dev/null | awk '{print $2,$4}' | grep -v '^lo '"])
_, npu_out, _ = run(["bash", "-c", "npu-smi info 2>/dev/null | tail -n 20"])
_, gid_out, _ = run(["bash", "-c", "cat /sys/class/infiniband/hrn5_0/ports/1/state 2>&1; for i in 0 1 2 3; do t=/sys/class/infiniband/hrn5_0/ports/1/gid_attrs/types/$i; g=/sys/class/infiniband/hrn5_0/ports/1/gids/$i; [ -f $t ] && echo gid$i=$(cat $t)|$(cat $g); done"])
out = {"hostname": socket.gethostname(), "ip4": ip_out[:400], "npu_tail": npu_out[:1200], "hrn5": gid_out[:500]}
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
        result: dict = _audit_wheels(args.get("wheel_025"), args.get("wheel_026"))
        if args.get("entry_host") and args.get("entry_port"):
            entry_script = _build_entry_probe(
                args.get("rank_table_path", "/user/config/jobstart_hccl.json"),
                args.get("peer_aliases", []),
                args.get("ws_dir", "/mnt/sfsturbo/tilexr/workspaces"),
            )
            result["entry"] = _ssh_python(
                ssh_bin,
                args["key_path"],
                args["entry_host"],
                int(args["entry_port"]),
                args.get("entry_user", "root"),
                entry_script,
                "W0",
                timeout=60,
            )
        if args.get("nb_port"):
            result["nb"] = _ssh_python(
                ssh_bin,
                args["key_path"],
                args["entry_host"],
                int(args["nb_port"]),
                args.get("nb_user", "ma-user"),
                _build_nb_probe(),
                "NB",
                timeout=35,
            )
        payload = json.dumps(result, ensure_ascii=True, separators=(",", ":"))
        sys.stdout.write(payload + "\n")
        return 0
    except Exception as exc:
        err = json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 400)}, ensure_ascii=True)
        sys.stderr.write(err + "\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
