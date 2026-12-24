#!/usr/bin/env python3
"""Generic silent-SSH diagnostic & cleanup for orphaned Stage 2 torchrun rendezvous."""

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
import warnings

warnings.simplefilter("ignore")

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

DIAG_KILL_PY = """import json, os, signal, subprocess, sys, time
tag = sys.argv[1]
me = os.getpid()
found = []
for p in os.listdir("/proc"):
    if not p.isdigit() or int(p) == me: continue
    try:
        raw = open(f"/proc/{p}/cmdline", "rb").read()
        c = raw.replace(bytes([0]), b" ").decode("utf-8", "replace").strip()
    except OSError:
        continue
    if tag in c or ("pretrain_omni" in c and "crosssp" in c):
        found.append({"pid": int(p), "cmd": c[:260]})
ss_out = subprocess.run(["ss", "-tnp"], capture_output=True, text=True, timeout=8).stdout
ss_hits = [l.strip()[:160] for l in ss_out.splitlines() if any(str(x["pid"]) in l for x in found)][:10]
killed = []
for x in found:
    try:
        os.kill(x["pid"], signal.SIGKILL)
        killed.append(x["pid"])
    except OSError:
        pass
if killed:
    time.sleep(2.0)
smi = subprocess.run(["npu-smi", "info"], capture_output=True, text=True, timeout=10).stdout
idle = sum(1 for l in smi.splitlines() if "No running processes found in NPU" in l)
left = []
for p in os.listdir("/proc"):
    if not p.isdigit() or int(p) == me: continue
    try:
        c = open(f"/proc/{p}/cmdline", "rb").read().decode("utf-8", "replace")
    except OSError:
        continue
    if tag in c or ("launch_omni" in c and "crosssp" in c):
        left.append(int(p))
ips = subprocess.run(["ip", "-4", "-o", "addr", "show", "up"], capture_output=True, text=True, timeout=8).stdout.splitlines()
eth0 = next((l.split()[3].split("/")[0] for l in ips if len(l.split()) >= 4 and l.split()[1] == "eth0"), "")
print("BD")
print(json.dumps({"host": os.uname().nodename, "eth0": eth0, "found": found, "ss_hits": ss_hits, "killed": killed, "idle": idle, "leftover": left}))
print("ED")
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
        tag = args["tag"]
        c_ssh = [ssh_bin] + opts + ["-p", str(int(args["entry_port"])), f"root@{args['entry_host']}"]
        p_ssh = [ssh_bin] + opts + ["-p", str(int(args["peer_port"])), f"{args['peer_user']}@{args['entry_host']}"]
        res = {}
        rc = subprocess.run(c_ssh + [f"python3 -B - {shlex.quote(tag)}"], input=DIAG_KILL_PY.encode("utf-8"), capture_output=True, timeout=45, creationflags=NO_WIN)
        cso = rc.stdout.decode("utf-8", "replace").replace("\r", "")
        res["worker0"] = json.loads(cso.split("BD\n", 1)[1].split("ED", 1)[0].strip()) if "BD\n" in cso and "ED" in cso else {"rc": rc.returncode}
        rp = subprocess.run(p_ssh + [f"python3 -B - {shlex.quote(tag)}"], input=DIAG_KILL_PY.encode("utf-8"), capture_output=True, timeout=45, creationflags=NO_WIN)
        pso = rp.stdout.decode("utf-8", "replace").replace("\r", "")
        res["peer"] = json.loads(pso.split("BD\n", 1)[1].split("ED", 1)[0].strip()) if "BD\n" in pso and "ED" in pso else {"rc": rp.returncode}

        # Check bidirectional TCP on test_port (default 29961)
        w_ip = res["worker0"].get("eth0", "")
        p_ip = res["peer"].get("eth0", "")
        tport = int(args.get("test_port", 29961))
        def tcp_test(srv_ssh, cli_ssh, srv_target_ip, port):
            holder = {}
            def srv():
                code = f"import socket; s=socket.socket(); s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1); s.bind(('0.0.0.0',{port})); s.listen(1); s.settimeout(10); c,_=s.accept(); d=c.recv(16); c.sendall(b'OK:'+d); c.close(); s.close(); print('SRV_OK')"
                r = subprocess.run(srv_ssh + [f"python3 -B -c {shlex.quote(code)}"], capture_output=True, text=True, timeout=20, creationflags=NO_WIN)
                holder["srv_rc"] = r.returncode
                holder["srv_out"] = (r.stdout or "").strip()[-80:]
            t = threading.Thread(target=srv); t.start()
            import time; time.sleep(1.5)
            ccode = f"import socket; s=socket.create_connection(({srv_target_ip!r},{port}),timeout=6); s.sendall(b'P'); print(s.recv(16)); s.close()"
            r = subprocess.run(cli_ssh + [f"python3 -B -c {shlex.quote(ccode)}"], capture_output=True, text=True, timeout=18, creationflags=NO_WIN)
            t.join(timeout=8)
            return {"ok": r.returncode == 0 and "OK:P" in (r.stdout or ""), "cli_rc": r.returncode, "cli_err": _clean(r.stderr, 150), **holder}
        if w_ip and p_ip:
            res["w_to_p"] = tcp_test(p_ssh, c_ssh, p_ip, tport)
            res["p_to_w"] = tcp_test(c_ssh, p_ssh, w_ip, tport + 1)

        # Also inspect worker0 & peer ranktable_v1_crosssp.json existence + node logs header
        sys.stdout.write(json.dumps(res, ensure_ascii=True, separators=(",", ":")) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
