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

exc = pathlib.Path('/mnt/share/megamoe-ep64-bench/DeepGEMM-Ascend-public/third-party/deep-jit/include/deep_jit/utils/exception.hpp')
lines = exc.read_text(errors='ignore').splitlines() if exc.is_file() else []
dw_lines = [f'{i+1}: {ln}' for i, ln in enumerate(lines) if 'dwfl' in ln.lower() or 'dwarf' in ln.lower()]
print(json.dumps({'dw_lines': dw_lines[:45]}, ensure_ascii=False))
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
