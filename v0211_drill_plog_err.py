#!/usr/bin/env python3
"""Read Ascend plog [ERROR] lines from exp1-r3 node0 and check link traffic tools."""
import argparse, json, shutil, subprocess, sys
from pathlib import Path

REMOTE = r'''import glob, json, os, shutil, subprocess, sys
plog_dir = sys.argv[1]
errs = []
for fn in sorted(glob.glob(plog_dir + "/**/*.log", recursive=True)):
    try:
        lines = open(fn, encoding="utf-8", errors="replace").read().splitlines()
    except OSError:
        continue
    for l in lines:
        if "[ERROR]" in l and any(k in l for k in ("HCCL", "HCC", "EI0", "EL0", "E19", "E20", "E39", "notify", "port", "comm", "sdma", "rdma", "urma", "jetty", "qp", "mem", "stream", "task", "timeout", "dup", "bind", "listen", "fail", "Fail")):
            s = l.strip()[:240]
            if s not in errs:
                errs.append(s)
                if len(errs) >= 24:
                    break
    if len(errs) >= 24:
        break
tools = {t: shutil.which(t) for t in ("ib_write_bw", "ib_send_bw", "ib_read_bw", "rdma_bw", "iperf3", "hccn_tool", "msnpureport")}
ib = sorted(os.listdir("/sys/class/infiniband")) if os.path.isdir("/sys/class/infiniband") else []
print("BP"); print(json.dumps({"plog_count": len(glob.glob(plog_dir + "/**/*.log", recursive=True)), "errs": errs, "tools": tools, "ib": ib})); print("EP")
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
