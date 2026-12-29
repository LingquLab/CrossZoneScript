#!/usr/bin/env python3
"""Read-only check of cluster worker states and our prior hog_r0_d0.log tail."""
import argparse, concurrent.futures, json, shlex, shutil, subprocess, sys
from pathlib import Path

REMOTE = r'''import concurrent.futures, json, os, subprocess, sys
from pathlib import Path
vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
my_ip = subprocess.run(["ip", "-4", "-o", "addr", "show", "eth0"], capture_output=True, text=True).stdout.split()[3].split("/")[0]
def ssh(ip, cmd):
    return ["ssh","-F","none","-T","-i","/root/.ssh/id_rsa","-p","2222","-o","StrictHostKeyChecking=no","-o","UserKnownHostsFile=/dev/null","-o","BatchMode=yes","-o","ConnectTimeout=8","-o","LogLevel=ERROR",f"root@{ip}",cmd]
code = (
    "import json, os, subprocess, sys\n"
    "s=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=10).stdout\n"
    "idle=sum(1 for l in s.splitlines() if 'No running processes found in NPU' in l)\n"
    "ps=subprocess.run(['ps','-eo','comm'],capture_output=True,text=True,timeout=5).stdout.splitlines()\n"
    "npu_procs=sorted(set(x for x in ps if any(k in x.lower() for k in ('python','a5_','perf_','torch','hccl'))))\n"
    "p=open(sys.argv[1]).read()[-400:] if os.path.isfile(sys.argv[1]) else ''\n"
    "print('BI'); print(json.dumps({'idle':idle,'procs':npu_procs[:5],'log':p})); print('EI')\n"
)
def one(it):
    ni, h = it
    lp = sys.argv[1]
    av = ["python3","-B","-",lp] if ni == 0 else ssh(h, f"python3 -B - {lp}")
    r = subprocess.run(av, input=code, capture_output=True, text=True, timeout=18)
    so = (r.stdout or "").replace("\r", "")
    if "BI\n" in so and "\nEI" in so:
        return str(ni), json.loads(so.split("BI\n",1)[1].split("\nEI",1)[0].strip())
    return str(ni), {"rc": r.returncode}
with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
    res = dict(ex.map(one, list(enumerate(vc))))
print("BP"); print(json.dumps(res)); print("EP")
'''

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--args-file", required=True)
    args = json.loads(Path(ap.parse_args().args_file).read_text(encoding="utf-8"))
    ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
    opts = ["-F","none","-T","-i",args["key_path"],"-p",str(int(args["entry_port"])),"-o","StrictHostKeyChecking=no","-o","UserKnownHostsFile=/dev/null","-o","BatchMode=yes","-o","IdentitiesOnly=yes","-o","ConnectTimeout=15","-o","LogLevel=ERROR"]
    r = subprocess.run([ssh_bin, *opts, f"root@{args['entry_host']}", f"{args['python_bin']} -B - {shlex.quote(args['log_path'])}"], input=REMOTE.encode("utf-8"), capture_output=True, timeout=60, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    so = r.stdout.decode("utf-8","replace").replace("\r","")
    if "BP\n" in so and "\nEP" in so:
        sys.stdout.write(so.split("BP\n",1)[1].split("\nEP",1)[0].strip()+"\n")
    else:
        sys.stdout.write(json.dumps({"rc": r.returncode, "err": r.stderr.decode("utf-8","replace")[-200:]})+"\n")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
