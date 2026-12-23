#!/usr/bin/env python3
"""Read-only probe of Chassis 6/4 worker IPs, NPU occupancy, and existing TileXR builds."""
import argparse
import base64
import json
from pathlib import Path
import subprocess
import sys


def find_ma_script():
    home = Path.home()
    for base in (
        home / ".codex/plugins/cache/lingqulab/modelarts-worker-ssh",
        home / ".codex/.tmp/marketplaces/lingqulab/plugins/modelarts-worker-ssh",
    ):
        if base.exists():
            hits = sorted(base.rglob("modelarts_workers.py"), reverse=True)
            if hits:
                return hits[0]
    raise RuntimeError("modelarts_workers.py not found")


def ma_exec(ma_script, job_file, workers, cmd, timeout=60):
    p = subprocess.run(
        [sys.executable, str(ma_script), "exec", "--input", str(job_file),
         "--workers", workers, "--cmd", cmd, "--json", "--timeout", str(timeout)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout + 30,
    )
    raw = p.stdout.strip()
    data = json.loads(raw) if raw.startswith("{") else {"raw": raw[-1000:], "err": p.stderr[-500:]}
    return p.returncode, data


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    ma_script = find_ma_script()
    job_file = Path(args["job_file"])

    # 1. Check worker-0..15 IPs, server index / superpod, and NPU occupancy
    probe_py = (
        "import json, re, subprocess\n"
        "ip = subprocess.check_output(['hostname', '-I'], text=True).split()[0]\n"
        "other, train_cnt = [], 0\n"
        "for dev in range(8):\n"
        "    out = subprocess.check_output(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(dev)], text=True)\n"
        "    for pid in re.findall('Process id:([0-9]+)', out):\n"
        "        try:\n"
        "            c = open(f'/proc/{pid}/cmdline', 'rb').read().replace(bytes([0]), b' ').decode('utf-8', 'replace').strip()\n"
        "        except Exception:\n"
        "            c = '?'\n"
        "        if 'synthetic-training-20261221T022447Z/train.py' in c:\n"
        "            train_cnt += 1\n"
        "        else:\n"
        "            other.append(f'd{dev}:{pid}:{c[:60]}')\n"
        "print(json.dumps({'ip': ip, 'train_npu': train_cnt, 'other': other[:4], 'other_cnt': len(other)}))\n"
    )
    b64 = base64.b64encode(probe_py.encode("utf-8")).decode("ascii")
    workers_all = ",".join(f"worker-{i}" for i in range(16))
    rc1, d1 = ma_exec(ma_script, job_file, workers_all, f"echo {b64} | base64 -d | python3 -", timeout=60)

    workers_info = {}
    if isinstance(d1, dict) and d1.get("workers"):
        for w in d1["workers"]:
            st = (w.get("stdout") or "").strip()
            try:
                workers_info[w["name"]] = json.loads(st)
            except Exception:
                workers_info[w["name"]] = {"ok": w.get("ok"), "raw": st[:200], "err": (w.get("stderr") or "")[:200]}
    else:
        workers_info = {"rc": rc1, "raw": str(d1)[:400]}

    # 2. Check existing TileXR / urma_bench on SFS Turbo
    find_sh = (
        "echo '=== WORKSPACES ==='\n"
        "ls -la /mnt/sfsturbo/tilexr/workspaces/ 2>/dev/null || true\n"
        "echo '=== URMA_BENCH ==='\n"
        "find /mnt/sfsturbo/tilexr/workspaces -maxdepth 6 -name urma_bench -type f 2>/dev/null | head -n 30 || true\n"
        "echo '=== TILEXR_REPOS ==='\n"
        "for d in /mnt/sfsturbo/tilexr/workspaces/*/repos/*TileXR* /mnt/sfsturbo/tilexr/workspaces/*/repos/*tilexr* /mnt/sfsturbo/tilexr/workspaces/*/*TileXR* /mnt/sfsturbo/tilexr/workspaces/*/*tilexr*; do\n"
        "  if [ -d \"$d/.git\" ]; then\n"
        "    echo \"$d : $(git -C \"$d\" rev-parse --short HEAD 2>/dev/null) $(git -C \"$d\" rev-parse --abbrev-ref HEAD 2>/dev/null)\"\n"
        "  elif [ -d \"$d\" ]; then\n"
        "    echo \"$d : (dir)\"\n"
        "  fi\n"
        "done\n"
        "echo '=== INSTALLS ==='\n"
        "ls -la /mnt/sfsturbo/tilexr/workspaces/hapi-dhp/installs/ 2>/dev/null || true\n"
    )
    fb64 = base64.b64encode(find_sh.encode("utf-8")).decode("ascii")
    rc2, d2 = ma_exec(ma_script, job_file, "worker-0", f"echo {fb64} | base64 -d | bash -s", timeout=60)
    sfs_out = d2["workers"][0].get("stdout", "") if isinstance(d2, dict) and d2.get("workers") else str(d2)[:600]

    # 3. Check green local repos under D:\1-code
    green_dirs = []
    base_dir = Path("D:/1-code")
    if base_dir.exists():
        for p in sorted(base_dir.iterdir()):
            if p.is_dir():
                subs = [c.name for c in sorted(p.iterdir()) if c.is_dir() and ("tilexr" in c.name.lower() or "deepgemm" in c.name.lower())]
                green_dirs.append({"dir": str(p), "matches": subs})

    print(json.dumps({
        "workers": workers_info,
        "sfs": sfs_out[:4000],
        "green_dirs": green_dirs[:30],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
