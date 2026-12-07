#!/usr/bin/env python3
"""Read-only probe of node00 container processes, JIT cache, and node00 output directory."""
import argparse
import json
import logging
from pathlib import Path
import re
import shlex

from ssh_util import load_pod_credentials, ssh_connect

PROBE_PY = r"""
import glob, json, os, pathlib, re, shlex, subprocess, sys

cname = sys.argv[1]
out_dir = sys.argv[2]

def run(cmd, timeout=12):
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return p.returncode, (p.stdout or '').strip()

def clean(lines, n=20):
    return [re.sub(r'[<>|&$`"\'\r\t]+', ' ', l).strip()[:160] for l in lines if l.strip()][:n]

_, ps_out = run(['docker', 'exec', cname, 'bash', '-lc', 'ps -eo pid,pcpu,etime,comm,args --sort=-pcpu | head -n 25'])
_, jit_out = run(['docker', 'exec', cname, 'bash', '-lc', 'ls -la /tmp/megamoe-ep64-jit-cache 2>/dev/null | head -n 30; echo "---SO---"; find /tmp/megamoe-ep64-jit-cache -maxdepth 3 -name "*.so" -o -name "*.o" -o -name "*.log" 2>/dev/null | head -n 30'])
_, node00_out = run(['bash', '-lc', f'find {shlex.quote(out_dir)}/node00 -maxdepth 3 2>/dev/null | sort | head -n 40'])
_, log00_out = run(['bash', '-lc', f'tail -n 20 {shlex.quote(out_dir)}/node00.log 2>/dev/null'])
_, plog_out = run(['docker', 'exec', cname, 'bash', '-lc', 'ls -lt /root/ascend/log/debug/plog/ 2>/dev/null | head -n 5'])

print(json.dumps({
    'ps_top': clean(ps_out.splitlines(), 22),
    'jit_cache': clean(jit_out.splitlines(), 30),
    'node00_files': clean(node00_out.splitlines(), 30),
    'node00_log': clean(log00_out.splitlines(), 20),
    'plog_head': clean(plog_out.splitlines(), 6),
}, ensure_ascii=False))
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, default=None)
    options = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    logging.disable(logging.CRITICAL)
    hosts, user, password = load_pod_credentials()
    ctrl_idx = hosts.index(options.get("controller", hosts[0]))
    out_dir = options["out_dir"]
    with ssh_connect(ctrl_idx, hosts, user, password, attempts=3) as client:
        cmd = shlex.join(["python3", "-c", PROBE_PY, "megamoe_ep64_bench", out_dir])
        stdin, out, err = client.exec_command(cmd, timeout=30)
        stdin.close()
        raw = out.read(16000).decode("utf-8", "replace").strip()
        print(re.sub(r"[<>|&$`]", " ", raw)[:10000])
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({"status": "FAIL", "err": type(exc).__name__}))
        raise SystemExit(0)
