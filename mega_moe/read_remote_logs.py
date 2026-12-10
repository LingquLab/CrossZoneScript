#!/usr/bin/env python3
"""Read specific log files inside deepep_test_ep64_94 (read-only)."""
import argparse
import json
from pathlib import Path
from ssh_util import PodSSH

REMOTE = r"""
import json, pathlib, subprocess, sys
paths = json.loads(sys.argv[1])
inner = r'''
import json, pathlib, sys
paths = json.loads(sys.argv[1])
out = {}
for p in paths:
    pp = pathlib.Path(p)
    if pp.is_file():
        txt = pp.read_text(errors='replace')
        out[p] = {'size': len(txt), 'head': txt[:1500], 'tail': txt[-3000:]}
    elif pp.is_dir():
        out[p] = {'ls': sorted(x.name for x in pp.iterdir())[:40]}
    else:
        out[p] = {'missing': True}
print(json.dumps(out))
'''
r = subprocess.run(['docker', 'exec', 'deepep_test_ep64_94', '/usr/bin/python3', '-c', inner, json.dumps(paths)],
                   capture_output=True, text=True, timeout=60)
print(r.stdout if r.returncode == 0 else json.dumps({'rc': r.returncode, 'err': r.stderr[-1000:]}))
"""

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text(encoding="utf-8"))
    ssh = PodSSH(target_host=args.get("controller", "141.61.94.99"))
    r = ssh.run_python(0, REMOTE, timeout=90, remote_args=[json.dumps(args["paths"])])
    print(r["stdout"] if r.get("ok") else json.dumps({"err": r.get("stderr", "")[:500]}))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
