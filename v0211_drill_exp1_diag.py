#!/usr/bin/env python3
"""Read exp1 failure log tails and kill strictly our own launch_exp1_/txr_hog_exp1.py PIDs if lingering."""
import argparse, json, shlex, shutil, subprocess, sys
from pathlib import Path

REMOTE = r'''import json, os, signal, subprocess, sys, time
from pathlib import Path
log_dir = Path(sys.argv[1])
tails = {}
for fn in ("node0.log", "node1.log", "node2.log", "node3.log"):
    p = log_dir / fn
    if p.is_file():
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        idx_err = next((i for i, l in enumerate(lines) if "Inner error" in l or "ERR00" in l or "EI00" in l or "E19" in l or "E39" in l or "E20" in l or "RuntimeError:" in l), None)
        if idx_err is not None:
            s0 = max(0, idx_err - 24)
            tails[fn] = [l.strip()[:220] for l in lines[s0:idx_err + 4]]
        else:
            tails[fn] = [l.strip()[:140] for l in lines[-4:]]
vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
def ssh(ip, cmd):
    return ["ssh","-F","none","-T","-i","/root/.ssh/id_rsa","-p","2222","-o","StrictHostKeyChecking=no","-o","UserKnownHostsFile=/dev/null","-o","BatchMode=yes","-o","ConnectTimeout=8","-o","LogLevel=ERROR",f"root@{ip}",cmd]
clean_code = (
    "import os, signal, subprocess, time\nme=os.getpid(); hit=[]\n"
    "for pid in os.listdir('/proc'):\n"
    "  if not pid.isdigit() or int(pid)==me: continue\n"
    "  try: c=open(f'/proc/{pid}/cmdline','rb').read().replace(b'\\x00',b' ').decode('utf-8','replace')\n"
    "  except OSError: continue\n"
    "  if any(k in c for k in ('launch_exp1_', 'txr_hog_exp1.py')): hit.append(int(pid))\n"
    "for p in hit:\n  try: os.kill(p, signal.SIGTERM)\n  except OSError: pass\n"
    "if hit:\n  time.sleep(1.0)\n  for p in hit:\n    try: os.kill(p, signal.SIGKILL)\n    except OSError: pass\n"
    "smi=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=10).stdout\n"
    "idle=sum(1 for l in smi.splitlines() if 'No running processes found in NPU' in l)\n"
    "print(f'I={idle} K={hit}')\n"
)
cleaned = {}
for idx in range(min(4, len(vc))):
    av = ["python3", "-B", "-"] if idx == 0 else ssh(vc[idx], "python3 -B -")
    r = subprocess.run(av, input=clean_code, capture_output=True, text=True, timeout=15)
    cleaned[str(idx)] = (r.stdout or "").strip()[-60:]
print("BD"); print(json.dumps({"tails": tails, "cleaned": cleaned})); print("ED")
'''

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--args-file", required=True)
    args = json.loads(Path(ap.parse_args().args_file).read_text(encoding="utf-8"))
    ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
    opts = ["-F","none","-T","-i",args["key_path"],"-p",str(int(args["entry_port"])),"-o","StrictHostKeyChecking=no","-o","UserKnownHostsFile=/dev/null","-o","BatchMode=yes","-o","IdentitiesOnly=yes","-o","ConnectTimeout=15","-o","LogLevel=ERROR"]
    r = subprocess.run([ssh_bin, *opts, f"root@{args['entry_host']}", f"{args['python_bin']} -B - {shlex.quote(args['log_dir'])}"], input=REMOTE.encode("utf-8"), capture_output=True, timeout=60, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    so = r.stdout.decode("utf-8","replace").replace("\r","")
    if "BD\n" in so and "\nED" in so:
        sys.stdout.write(so.split("BD\n",1)[1].split("\nED",1)[0].strip()+"\n")
    else:
        sys.stdout.write(json.dumps({"rc": r.returncode, "err": r.stderr.decode("utf-8","replace")[-200:]})+"\n")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
