#!/usr/bin/env python3
"""Clean strictly our own gatea_a_/gatea_b_ PIDs on worker-0..3 and print logs_a/logs_b diagnostics."""
import argparse, json, shlex, shutil, subprocess, sys
from pathlib import Path

REMOTE = r'''import json, os, signal, subprocess, sys, time
from pathlib import Path
base = Path(sys.argv[1])
logs = {}
for sub in ("logs_a", "logs_b"):
    d = base / "s32" / sub
    logs[sub] = {}
    for fn in ("node0.log", "node1.log"):
        p = d / fn
        if p.is_file():
            ls = p.read_text(encoding="utf-8", errors="replace").splitlines()
            if sub == "logs_b":
                err_l = [x.strip()[:220] for x in ls if any(k in x for k in ("Traceback", "Error", "ERROR", "Exception", "FAIL", "fail", "S3_", "S4_", "status", "rc=", "aborted", "assert", "Assert", "RuntimeError", "ValueError"))][:24]
                logs[sub][fn] = {"n": len(ls), "err_lines": err_l, "tail35": [x.strip()[:200] for x in ls[-35:]]}
            else:
                logs[sub][fn] = {"n": len(ls), "tail10": [x.strip()[:200] for x in ls[-10:]]}
out_files = sorted(p.name for p in (base / "s32/out").glob("*")) if (base / "s32/out").is_dir() else []
vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
def ssh(ip, cmd):
    return ["ssh","-F","none","-T","-i","/root/.ssh/id_rsa","-p","2222","-o","StrictHostKeyChecking=no","-o","UserKnownHostsFile=/dev/null","-o","BatchMode=yes","-o","ConnectTimeout=8","-o","LogLevel=ERROR",f"root@{ip}",cmd]
clean = (
    "import os, signal, subprocess, time\nme=os.getpid(); hit=[]\n"
    "for pid in os.listdir('/proc'):\n"
    "  if not pid.isdigit() or int(pid)==me: continue\n"
    "  try: c=open(f'/proc/{pid}/cmdline','rb').read().replace(b'\\x00',b' ').decode('utf-8','replace')\n"
    "  except OSError: continue\n"
    "  if any(k in c for k in ('gatea_a_', 'gatea_b_')): hit.append(int(pid))\n"
    "for p in hit:\n  try: os.kill(p, signal.SIGTERM)\n  except OSError: pass\n"
    "if hit:\n  time.sleep(1.5)\n  for p in hit:\n    try: os.kill(p, signal.SIGKILL)\n    except OSError: pass\n"
    "smi=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=10).stdout\n"
    "idle=sum(1 for l in smi.splitlines() if 'No running processes found in NPU' in l)\n"
    "print(f'I={idle} K={len(hit)}')\n"
)
cleaned = {}
for idx in range(min(4, len(vc))):
    av = ["python3", "-B", "-"] if idx == 0 else ssh(vc[idx], "python3 -B -")
    r = subprocess.run(av, input=clean, capture_output=True, text=True, timeout=20)
    cleaned[str(idx)] = (r.stdout or "").strip()[-40:]
print("BGD"); print(json.dumps({"logs": logs, "out_files": out_files[:12], "cleaned": cleaned})); print("EGD")
'''

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--args-file", required=True)
    args = json.loads(Path(ap.parse_args().args_file).read_text(encoding="utf-8"))
    ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
    opts = ["-F","none","-T","-i",args["key_path"],"-p",str(int(args["entry_port"])),"-o","StrictHostKeyChecking=no","-o","UserKnownHostsFile=/dev/null","-o","BatchMode=yes","-o","IdentitiesOnly=yes","-o","ConnectTimeout=15","-o","LogLevel=ERROR"]
    r = subprocess.run([ssh_bin, *opts, f"root@{args['entry_host']}", f"{args['python_bin']} -B - {shlex.quote(args['run_root'])}"], input=REMOTE.encode("utf-8"), capture_output=True, timeout=90, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    so = r.stdout.decode("utf-8","replace").replace("\r","")
    if "BGD\n" in so and "\nEGD" in so:
        sys.stdout.write(so.split("BGD\n",1)[1].split("\nEGD",1)[0].strip()+"\n")
    else:
        sys.stdout.write(json.dumps({"rc": r.returncode, "err": r.stderr.decode("utf-8","replace")[-200:]})+"\n")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
