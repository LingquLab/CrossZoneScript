"""Remote orchestrator on .81: official graph clock-align Dispatch D0/D1 + matching Combine V0/V1/V2."""

import concurrent.futures
import json
import os
import pathlib
import re
import subprocess
import sys
import time



def check_cards_idle():
    smi_m = subprocess.run(["npu-smi", "info", "-m"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=15)
    maps = []
    for ln in smi_m.stdout.splitlines():
        a = ln.split()
        if len(a) >= 5 and all(x.isdigit() for x in a[:4]):
            maps.append((int(a[0]), int(a[2])))

    def probe(mc):
        b, c = mc
        ha = ["npu-smi", "info", "-t", "health", "-i", str(b)] + (["-c", str(c)] if c else [])
        pa = ["npu-smi", "info", "-t", "proc-mem", "-i", str(b)] + (["-c", str(c)] if c else [])
        h = subprocess.run(ha, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=10)
        p = subprocess.run(pa, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=10)
        ok = h.returncode == 0 and any("health status" in l.lower() and "ok" in l.lower() for l in h.stdout.splitlines())
        pids = re.findall(r"Process id\s*:\s*(\d+)", p.stdout, re.I)
        return (b, ok, p.returncode == 0 and not pids and "no process in device" in p.stdout.lower())

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        cards = list(pool.map(probe, maps))
    ok_cards = sum(1 for x in cards if x[1])
    busy = [x[0] for x in cards if not x[2]]
    return {"ok": ok_cards, "busy": len(busy), "idle16": len(cards) == 16 and ok_cards == 16 and not busy}

