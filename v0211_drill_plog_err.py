#!/usr/bin/env python3
"""Read Ascend plog [ERROR] lines from exp1-r3 node0 and check link traffic tools."""
import argparse, json, shutil, subprocess, sys
from pathlib import Path

REMOTE = r'''import glob, json, os, re, shutil, subprocess, sys
plog_dir = sys.argv[1]
errs = []
for fn in sorted(glob.glob(plog_dir + "/**/*.log", recursive=True)):
    try:
        lines = open(fn, encoding="utf-8", errors="replace").read().splitlines()
    except OSError:
        continue
    for l in lines:
        if "16666" in l or "ServerInit" in l or "HRaSocket" in l or "port[" in l.lower():
            s = l.strip()[:260]
            if s not in errs:
                errs.append(s)
                if len(errs) >= 12:
                    break
    if len(errs) >= 12:
        break
env_hits = set()
so_hits = glob.glob("/usr/local/Ascend/cann-9.2.2/aarch64-linux/lib64/libhccl*.so") + glob.glob("/usr/local/Ascend/cann-9.2.2/lib64/libhccl*.so") + glob.glob("/usr/local/Ascend/cann-9.2.2/**/liborion*.so", recursive=True)
for sp in so_hits[:6]:
    try:
        data = open(sp, "rb").read()
    except OSError:
        continue
    for m in re.findall(rb"HCCL_[A-Z0-9_]*PORT[A-Z0-9_]*", data):
        env_hits.add(m.decode("ascii", "ignore"))
    for m in re.findall(rb"HCCL_[A-Z0-9_]*SOCK[A-Z0-9_]*", data):
        env_hits.add(m.decode("ascii", "ignore"))
    for m in re.findall(rb"HCCL_[A-Z0-9_]*RA_[A-Z0-9_]*", data):
        env_hits.add(m.decode("ascii", "ignore"))
print("BP"); print(json.dumps({"port_errs": errs, "so_hits": so_hits[:6], "hccl_port_envs": sorted(env_hits)})); print("EP")
'''

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--args-file", required=True)
    args = json.loads(Path(ap.parse_args().args_file).read_text(encoding="utf-8"))
    ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
    opts = ["-F","none","-T","-i",args["key_path"],"-p",str(int(args["entry_port"])),"-o","StrictHostKeyChecking=no","-o","UserKnownHostsFile=/dev/null","-o","BatchMode=yes","-o","IdentitiesOnly=yes","-o","ConnectTimeout=15","-o","LogLevel=ERROR"]
    r = subprocess.run([ssh_bin, *opts, f"root@{args['entry_host']}", f"{args['python_bin']} -B - {args['plog_dir']}"], input=REMOTE.encode("utf-8"), capture_output=True, timeout=60, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    so = r.stdout.decode("utf-8","replace").replace("\r","")
    if "BP\n" in so and "\nEP" in so:
        sys.stdout.write(so.split("BP\n",1)[1].split("\nEP",1)[0].strip()+"\n")
    else:
        sys.stdout.write(json.dumps({"rc": r.returncode, "err": r.stderr.decode("utf-8","replace")[-200:]})+"\n")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
