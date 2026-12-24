#!/usr/bin/env python3
"""Generic silent-SSH diagnostic for crosssp16p-r2 EI0015 error and bidirectional eth0/ens TCP."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import warnings

warnings.simplefilter("ignore")

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

READ_ERR_PY = """import json, subprocess, sys
from pathlib import Path
log_p = Path(sys.argv[1])
plog_dir = Path(sys.argv[2])
txt = log_p.read_text(encoding="utf-8", errors="replace") if log_p.is_file() else ""
ei = [l.strip()[:260] for l in txt.splitlines() if any(k in l for k in ("EI0015", "Communication_Error", "rootInfo", "socket", "connect", "timed out", "refused", "ERR00100", "ranktable", "HCCL"))]
plogs = []
if plog_dir.is_dir():
    for fp in sorted(plog_dir.rglob("*.log"))[:4]:
        pt = fp.read_text(encoding="utf-8", errors="replace")
        for l in pt.splitlines():
            if any(k in l for k in ("[ERROR]", "EI0015", "connect", "socket", "errno", "rootInfo", "ip[", "port[")):
                plogs.append(f"{fp.name}: {l.strip()[:200]}")
        if len(plogs) >= 18:
            break
ips = subprocess.run(["ip", "-4", "-o", "addr", "show", "up"], capture_output=True, text=True, timeout=8).stdout.splitlines()
eth0 = next((l.split()[3].split("/")[0] for l in ips if len(l.split()) >= 4 and l.split()[1] == "eth0"), "")
ens0 = next((l.split()[3].split("/")[0] for l in ips if len(l.split()) >= 4 and l.split()[1].startswith("ens")), "")
rt = subprocess.run(["ip", "route"], capture_output=True, text=True, timeout=8).stdout.splitlines()[:10]
print("BDR")
print(json.dumps({"eth0": eth0, "ens0": ens0, "ei": ei[:16], "plogs": plogs[:18], "routes": [l[:120] for l in rt]}))
print("EDR")
"""


def _clean(text: object, limit: int = 800) -> str:
    s = str(text).replace("\r\n", "\n").replace("\r", "\n")
    s = CTRL_RE.sub("?", s)
    return s if len(s) <= limit else s[:limit] + "...[trunc]"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
        if not Path(ssh_bin).is_file():
            ssh_bin = shutil.which("ssh") or ssh_bin
        opts = [
            "-F", "none", "-T", "-i", args["key_path"],
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
            "-o", "LogLevel=ERROR",
        ]
        c_ssh = [ssh_bin] + opts + ["-p", str(int(args["entry_port"])), f"root@{args['entry_host']}"]
        p_ssh = [ssh_bin] + opts + ["-p", str(int(args["peer_port"])), f"{args['peer_user']}@{args['entry_host']}"]
        w_ip = args["worker_ip"]
        wport = int(args.get("wport", 2222))
        def w_cmd(cmd):
            if args.get("worker_is_0", False):
                return cmd
            return f"ssh -F none -T -i /root/.ssh/id_rsa -p {wport} -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o BatchMode=yes -o ConnectTimeout=10 -o LogLevel=ERROR root@{w_ip} {shlex.quote(cmd)}"

        res = {}
        rc = subprocess.run(c_ssh + [w_cmd(f"python3 -B - {shlex.quote(args['c_log'])} {shlex.quote(args['c_plog'])}")], input=READ_ERR_PY.encode("utf-8"), capture_output=True, timeout=45, creationflags=NO_WIN)
        cso = rc.stdout.decode("utf-8", "replace").replace("\r", "")
        res["cluster"] = json.loads(cso.split("BDR\n", 1)[1].split("EDR", 1)[0].strip()) if "BDR\n" in cso and "EDR" in cso else {"rc": rc.returncode, "err": _clean(rc.stderr.decode("utf-8", "replace"), 250)}
        rp = subprocess.run(p_ssh + [f"python3 -B - {shlex.quote(args['p_log'])} {shlex.quote(args['p_plog'])}"], input=READ_ERR_PY.encode("utf-8"), capture_output=True, timeout=45, creationflags=NO_WIN)
        pso = rp.stdout.decode("utf-8", "replace").replace("\r", "")
        res["peer"] = json.loads(pso.split("BDR\n", 1)[1].split("EDR", 1)[0].strip()) if "BDR\n" in pso and "EDR" in pso else {"rc": rp.returncode, "err": _clean(rp.stderr.decode("utf-8", "replace"), 250)}

        # Full 4-way TCP matrix: eth0 & ens0 in BOTH directions (capture full err string!)
        ce0, cn0 = res["cluster"].get("eth0", ""), res["cluster"].get("ens0", "")
        pe0, pn0 = res["peer"].get("eth0", ""), res["peer"].get("ens0", "")
        def probe(srv_argv_base, cli_argv_base, bind_ip, target_ip, port):
            h = {}
            def srv():
                code = f"import socket; s=socket.socket(); s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1); s.bind(({bind_ip!r},{port})); s.listen(1); s.settimeout(8); c,_=s.accept(); d=c.recv(8); c.sendall(b'OK'); c.close(); s.close(); print('S_OK')"
                r = subprocess.run(srv_argv_base(f"python3 -B -c {shlex.quote(code)}"), capture_output=True, text=True, timeout=18, creationflags=NO_WIN)
                h["srv_rc"] = r.returncode; h["srv_err"] = _clean(r.stderr, 160)
            t = threading.Thread(target=srv); t.start(); time.sleep(1.5)
            cc = f"import socket; s=socket.create_connection(({target_ip!r},{port}),timeout=5); s.sendall(b'Q'); print(s.recv(8)); s.close()"
            r = subprocess.run(cli_argv_base(f"python3 -B -c {shlex.quote(cc)}"), capture_output=True, text=True, timeout=16, creationflags=NO_WIN)
            t.join(timeout=8)
            h["ok"] = (r.returncode == 0 and "OK" in (r.stdout or ""))
            h["cli_err"] = _clean(r.stderr, 180)
            return h
        wb = lambda cmd: c_ssh + [w_cmd(cmd)]
        pb = lambda cmd: p_ssh + [cmd]
        tp = int(args.get("test_port", 39210))
        if ce0 and pe0:
            res["w_to_p_eth0"] = probe(pb, wb, "0.0.0.0", pe0, tp)
            res["p_to_w_eth0"] = probe(wb, pb, "0.0.0.0", ce0, tp + 1)
        if cn0 and pn0:
            res["w_to_p_ens0"] = probe(pb, wb, "0.0.0.0", pn0, tp + 2)
            res["p_to_w_ens0"] = probe(wb, pb, "0.0.0.0", cn0, tp + 3)

        # Also check ping/icmp or other port (e.g. 60000) p->w in case it's port-range ACL
        if ce0:
            res["p_to_w_60000"] = probe(wb, pb, "0.0.0.0", ce0, 60000)

        sys.stdout.write(json.dumps(res, ensure_ascii=True, separators=(",", ":")) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
