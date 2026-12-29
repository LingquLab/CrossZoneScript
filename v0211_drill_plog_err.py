#!/usr/bin/env python3
"""Read Ascend plog [ERROR] lines from exp1-r3 node0 and check link traffic tools."""
import argparse, json, shutil, subprocess, sys
from pathlib import Path

REMOTE = r'''import glob, json, os, shlex, subprocess, sys
lt = sys.argv[1]
vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
def ssh(ip, cmd):
    return ["ssh","-F","none","-T","-i","/root/.ssh/id_rsa","-p","2222","-o","StrictHostKeyChecking=no","-o","UserKnownHostsFile=/dev/null","-o","BatchMode=yes","-o","ConnectTimeout=8","-o","LogLevel=ERROR",f"root@{ip}",cmd]
code = f"import glob, json\nout={{}}\nfor f in sorted(glob.glob({(lt + '/hog_e1_*.log')!r}))[:4]:\n  t=open(f,encoding='utf-8',errors='replace').read()\n  out[f.split('/')[-1]]=t[-400:]\nerrs=[]\nfor f in sorted(glob.glob({(lt + '/plog_hog_e1/**/*.log')!r},recursive=True))[:40]:\n  for l in open(f,encoding='utf-8',errors='replace').read().splitlines():\n    if '[ERROR]' in l:\n      s=l.strip()[:200]\n      if s not in errs: errs.append(s)\n    if len(errs)>=6: break\n  if len(errs)>=6: break\nout['_plog_errs']=errs\nprint(json.dumps(out))"
res = {}
for idx in (0, 1):
    av = ["python3", "-B", "-c", code] if idx == 0 else ssh(vc[idx], f"python3 -B -c {shlex.quote(code)}")
    r = subprocess.run(av, capture_output=True, text=True, timeout=15)
    try:
        res[str(idx)] = json.loads((r.stdout or "").strip().splitlines()[-1])
    except Exception:
        res[str(idx)] = {"rc": r.returncode, "out": (r.stdout or "")[-200:], "err": (r.stderr or "")[-200:]}
print("BP"); print(json.dumps(res)); print("EP")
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
