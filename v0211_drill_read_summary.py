#!/usr/bin/env python3
"""Read compact digest (<10 KB) of exp1/exp2/exp4 summary JSON persisted on SFS."""
import argparse, json, shlex, shutil, subprocess, sys
from pathlib import Path

REMOTE = r'''import json, sys
p = sys.argv[1]
d = json.loads(open(p, encoding="utf-8").read())
for s in d.get("segs", []):
    hc = s.get("analyze_hccl") or {}
    if isinstance(hc.get("summary"), dict):
        sm = hc["summary"]
        hc["summary"] = {k: sm[k] for k in list(sm.keys())[:10]}
        # Cap any nested lists
        for k, v in list(hc["summary"].items()):
            if isinstance(v, list) and len(v) > 3:
                hc["summary"][k] = f"list[{len(v)}]"
            elif isinstance(v, dict) and len(json.dumps(v)) > 400:
                hc["summary"][k] = f"dict[{len(v)}]"
    if isinstance(hc.get("top_family"), dict):
        tf = hc["top_family"]
        hc["top_family"] = {k: tf[k] for k in ("family", "count", "max_gap_ns", "median_gap_ns", "rank", "op", "p95_ns", "max_ns", "median_ns", "step") if k in tf}
    if isinstance(hc.get("top_slow_steps"), list):
        hc["top_slow_steps"] = hc["top_slow_steps"][:3]
    s["analyze_hccl"] = hc
print("BR"); print(json.dumps(d)); print("ER")
'''

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--args-file", required=True)
    args = json.loads(Path(ap.parse_args().args_file).read_text(encoding="utf-8"))
    ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
    opts = ["-F","none","-T","-i",args["key_path"],"-p",str(int(args["entry_port"])),"-o","StrictHostKeyChecking=no","-o","UserKnownHostsFile=/dev/null","-o","BatchMode=yes","-o","IdentitiesOnly=yes","-o","ConnectTimeout=15","-o","LogLevel=ERROR"]
    r = subprocess.run([ssh_bin, *opts, f"root@{args['entry_host']}", f"{args['python_bin']} -B - {shlex.quote(args['summary_path'])}"], input=REMOTE.encode("utf-8"), capture_output=True, timeout=60, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    so = r.stdout.decode("utf-8","replace").replace("\r","")
    if "BR\n" in so and "\nER" in so:
        sys.stdout.write(so.split("BR\n",1)[1].split("\nER",1)[0].strip()+"\n")
    else:
        sys.stdout.write(json.dumps({"rc": r.returncode, "err": r.stderr.decode("utf-8","replace")[-200:]})+"\n")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
