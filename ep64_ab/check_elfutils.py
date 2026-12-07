#!/usr/bin/env python3
"""Check where elfutils/libdwfl.h or elfutils-devel rpm/repo is available on 141.61.94.70."""
import argparse
import json
import logging
from pathlib import Path
import re
import shlex

from ssh_util import load_pod_credentials, ssh_connect

CHECK_PY = r"""
import glob, json, os, pathlib, subprocess

def run(cmd, timeout=15):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or '').strip()
    except Exception as e:
        return -1, type(e).__name__

out = {}
_, s = run(['bash', '-lc', 'find /usr /opt /mnt/local_yum /mnt/cdrom -name "*libdwfl*" -o -name "*elfutils-devel*" 2>/dev/null | head -n 20'])
out['find_hits'] = s.splitlines()[:20]
_, s = run(['bash', '-lc', 'ls /etc/yum.repos.d/ /mnt/local_yum/ 2>/dev/null | head -n 30'])
out['yum_dirs'] = s.splitlines()[:30]
_, s = run(['bash', '-lc', 'dnf list available "*elfutils*" 2>/dev/null | head -n 15 || yum list available "*elfutils*" 2>/dev/null | head -n 15'])
out['dnf_avail'] = s.splitlines()[:15]
_, s = run(['bash', '-lc', 'docker exec megamoe_ep64_bench bash -lc "ls /etc/yum.repos.d/ 2>/dev/null; rpm -qa | grep -i elfutils; ls /usr/lib64/libdw* /lib64/libdw* 2>/dev/null"'])
out['container_elf'] = s.splitlines()[:15]
exc = pathlib.Path('/mnt/share/megamoe-ep64-bench/DeepGEMM-Ascend-public/third-party/deep-jit/include/deep_jit/utils/exception.hpp')
out['exc_head'] = exc.read_text(errors='ignore').splitlines()[:30] if exc.is_file() else []
print(json.dumps(out, ensure_ascii=False))
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, default=None)
    ns = parser.parse_args()
    options = json.loads(ns.args_file.read_text(encoding="utf-8")) if ns.args_file else {}
    logging.disable(logging.CRITICAL)
    hosts, user, password = load_pod_credentials()
    ctrl_idx = hosts.index(options.get("controller", hosts[0]))
    with ssh_connect(ctrl_idx, hosts, user, password, attempts=3) as client:
        stdin, out, err = client.exec_command(shlex.join(["python3", "-c", CHECK_PY]), timeout=45)
        stdin.close()
        raw = out.read(16000).decode("utf-8", "replace").strip()
        print(re.sub(r"[<>|&$`]", " ", raw)[:3600])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
