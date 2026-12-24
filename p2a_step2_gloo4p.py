#!/usr/bin/env python3
"""Generic silent runner for 4-rank multi-process PyTorch Gloo DynamicControlPlane smoke test."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import warnings

warnings.simplefilter("ignore")

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

GLOO_CHILD_PY = """import json, os, sys, time
from pathlib import Path
from types import SimpleNamespace
import torch
import torch.distributed as dist
from tilexr_straggler.dynamic_control import DynamicControlPlane

def main():
    cap_dir = Path(sys.argv[1])
    out_dir = Path(sys.argv[2])
    rank = int(os.environ["RANK"])
    world = int(os.environ["WORLD_SIZE"])
    dist.init_process_group(backend="gloo", rank=rank, world_size=world)
    group = dist.new_group(list(range(world)), backend="gloo")

    bcast_count = 0
    gather_count = 0
    recal_steps = []

    def bcast(payload):
        nonlocal bcast_count
        bcast_count += 1
        box = [payload]
        dist.broadcast_object_list(box, src=0, group=group)
        return box[0]

    def gather(payload):
        nonlocal gather_count
        gather_count += 1
        out = [None] * world
        dist.all_gather_object(out, payload, group=group)
        return out

    def on_recal(step, params):
        recal_steps.append(step)
        return {"status": "ok", "step": step, "generation": len(recal_steps) + 1}

    win = SimpleNamespace(rank=rank, world_size=world, _clock_info={})
    trig = cap_dir / ".trigger"
    ctrl = DynamicControlPlane(
        window=win,
        capture_dir=cap_dir,
        rank=rank,
        world_size=world,
        broadcast=bcast,
        gather=gather,
        sync_interval=10,
        recalibrate_every_steps=0,
        on_recalibrate=on_recal,
    )

    # 1. Non-sync steps 1..9 -> 0 broadcasts
    for s in range(1, 10):
        assert ctrl.on_sync_step(s) is None
    assert bcast_count == 0, f"expected 0 bcasts before step 10, got {bcast_count}"
    phase1_bcasts = bcast_count

    # 2. Write valid .trigger before step 10 (recalibrate + placeholders + next_sync_interval=5)
    dist.barrier(group)
    if rank == 0:
        cap_dir.mkdir(parents=True, exist_ok=True)
        tmp = cap_dir / ".trigger.tmp"
        tmp.write_text(json.dumps({
            "cmd_id": "gloo-trig-1",
            "actions": ["recalibrate", "dump_snapshot", "link_check"],
            "next_sync_interval": 5,
        }), encoding="utf-8")
        tmp.replace(trig)
    dist.barrier(group)
    ev10 = ctrl.on_sync_step(10)
    assert ev10 is not None and bcast_count == 1
    assert recal_steps == [10]
    assert ctrl.next_sync_step == 15, f"expected next_sync_step=15, got {ctrl.next_sync_step}"
    assert ev10["results"]["dump_snapshot"] == {"status": "not_configured"}
    assert ev10["results"]["link_check"] == {"status": "not_configured"}
    assert ev10["results"]["recalibrate"]["generation"] == 2
    assert ev10["pause_ms"] >= 0.0

    # 3. Steps 11..14 -> 0 extra broadcasts; step 15 keeps identical .trigger -> cmd_id dedup
    for s in range(11, 15):
        assert ctrl.on_sync_step(s) is None
    assert bcast_count == 1
    ev15 = ctrl.on_sync_step(15)
    assert ev15 is None, f"duplicate cmd_id should dedup, got {ev15}"
    assert bcast_count == 2
    assert recal_steps == [10]
    assert ctrl.next_sync_step == 20
    assert len(win._clock_info["dynamic_events"]) == 1

    # 4. Steps 16..19 -> 0 broadcasts; overwrite .trigger with corrupt JSON before step 20
    for s in range(16, 20):
        assert ctrl.on_sync_step(s) is None
    dist.barrier(group)
    if rank == 0:
        tmp = cap_dir / ".trigger.tmp"
        tmp.write_text("{corrupt json", encoding="utf-8")
        tmp.replace(trig)
    dist.barrier(group)
    ev20 = ctrl.on_sync_step(20)
    assert ev20 is None, f"corrupt json should be ignored, got {ev20}"
    assert bcast_count == 3
    assert recal_steps == [10]
    assert ctrl.next_sync_step == 25

    # 5. Checkpoint resume re-anchor starting at step=5001 (sync=100, recal=200)
    win_r = SimpleNamespace(rank=rank, world_size=world, _clock_info={})
    recal_r = []
    bcast_r = 0

    def bcast2(payload):
        nonlocal bcast_r
        bcast_r += 1
        box = [payload]
        dist.broadcast_object_list(box, src=0, group=group)
        return box[0]

    def recal2(step, params):
        recal_r.append(step)
        return {"status": "ok", "step": step}

    ctrl_r = DynamicControlPlane(
        window=win_r,
        capture_dir=cap_dir,
        rank=rank,
        world_size=world,
        broadcast=bcast2,
        gather=gather,
        sync_interval=100,
        recalibrate_every_steps=200,
        on_recalibrate=recal2,
    )
    for s in range(5001, 5100):
        assert ctrl_r.on_sync_step(s) is None
    assert bcast_r == 0, f"resume re-anchor must not broadcast, got {bcast_r}"
    assert ctrl_r.next_sync_step == 5100
    assert recal_r == []

    dist.barrier(group)
    if rank == 0:
        tmp = cap_dir / ".trigger.tmp"
        tmp.write_text(json.dumps({"cmd_id": "resume-5100", "actions": ["dump_snapshot"]}), encoding="utf-8")
        tmp.replace(trig)
    dist.barrier(group)
    ev5100 = ctrl_r.on_sync_step(5100)
    assert ev5100 is not None and bcast_r == 1 and recal_r == []
    assert ev5100["results"]["dump_snapshot"] == {"status": "not_configured"}
    assert ctrl_r.next_sync_step == 5200

    for s in range(5101, 5200):
        assert ctrl_r.on_sync_step(s) is None
    assert bcast_r == 1
    ev5200 = ctrl_r.on_sync_step(5200)
    assert ev5200 is not None and bcast_r == 2 and recal_r == [5200]
    assert ctrl_r.next_sync_step == 5300

    # Also test invalid JSON payload schema (non-dict) and >64KB trigger safely ignored
    dist.barrier(group)
    if rank == 0:
        trig.write_text("x" * (65 * 1024), encoding="utf-8")
    dist.barrier(group)
    assert ctrl_r.on_sync_step(5300) is None
    assert bcast_r == 3 and recal_r == [5200]

    # Collect per-rank summary
    summary = {
        "rank": rank,
        "phase1_bcasts": phase1_bcasts,
        "main_bcasts": bcast_count,
        "main_gathers": gather_count,
        "main_recal_steps": recal_steps,
        "main_events": len(win._clock_info.get("dynamic_events", [])),
        "ev10_pause_ms": ev10["pause_ms"],
        "ev10_results": ev10["results"],
        "ev10_next_interval": ev10["next_sync_interval"],
        "resume_bcasts": bcast_r,
        "resume_recal_steps": recal_r,
        "resume_events": len(win_r._clock_info.get("dynamic_events", [])),
        "final_next_sync_step": ctrl_r.next_sync_step,
        "all_ok": True,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"rank{rank}.json").write_text(json.dumps(summary), encoding="utf-8")
    dist.barrier(group)
    dist.destroy_process_group(group)
    dist.destroy_process_group()

if __name__ == "__main__":
    main()
"""

REMOTE_GLOO_PY = """import json, os, shutil, socket, subprocess, sys, time
from pathlib import Path

ws = Path(sys.argv[1])
child_code = sys.argv[2]
run_dir = ws / "gloo4p-smoke-r1"
if run_dir.exists():
    shutil.rmtree(run_dir)
run_dir.mkdir(parents=True, exist_ok=True)
cap_dir = run_dir / "capture"
out_dir = run_dir / "out"
cap_dir.mkdir(parents=True, exist_ok=True)
script = run_dir / "gloo_child.py"
script.write_text(child_code, encoding="utf-8")

# Find a free port
with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]

env = dict(os.environ)
py_bin = os.path.dirname(sys.executable)
env["PATH"] = f"{py_bin}:" + env.get("PATH", "")
env["GLOO_SOCKET_IFNAME"] = "lo"
for k in ("IBV_DRIVERS", "RDMAV_DRIVERS", "TILEXR_RDMA_MODE", "TILEXR_CLOCK_INTER_POD_BACKEND", "TILEXR_CLOCK_TRANSPORT", "LD_PRELOAD"):
    env.pop(k, None)

torchrun = str(Path(py_bin) / "torchrun")
cmd = [torchrun, "--standalone", "--nproc_per_node=4", f"--master_port={port}", str(script), str(cap_dir), str(out_dir)]
t0 = time.monotonic()
r = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=120)
dt = round(time.monotonic() - t0, 3)

ranks = {}
for i in range(4):
    rp = out_dir / f"rank{i}.json"
    if rp.is_file():
        ranks[str(i)] = json.loads(rp.read_text(encoding="utf-8"))

print("BG4")
print(json.dumps({
    "rc": r.returncode,
    "wall_s": dt,
    "port": port,
    "ranks": ranks,
    "stderr_tail": (r.stderr or "").replace("\\r", "")[-600:] if r.returncode != 0 else "",
}))
print("EG4")
"""


def _clean(text: object, limit: int = 800) -> str:
    s = str(text).replace("\r\n", "\n").replace("\r", "\n")
    s = CTRL_RE.sub("?", s)
    return s if len(s) <= limit else s[:limit] + "...[trunc]"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
        if not Path(ssh_bin).is_file():
            ssh_bin = shutil.which("ssh") or ssh_bin
        opts = [
            "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["entry_port"])),
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
            "-o", "LogLevel=ERROR", f"root@{args['entry_host']}",
        ]
        # Pass REMOTE_GLOO_PY via stdin, child code encoded via python wrapper arg? No, inject cleanly!
        payload = REMOTE_GLOO_PY.replace('child_code = sys.argv[2]', f'child_code = {GLOO_CHILD_PY!r}')
        r = subprocess.run(
            [ssh_bin] + opts + [f"PY=/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3.11; [ -x \"$PY\" ] || PY=python3; \"$PY\" -B - {shlex.quote(args['remote_ws'])}"],
            input=payload.encode("utf-8"), capture_output=True, timeout=180, creationflags=NO_WIN,
        )
        so = r.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BG4\n" in so and "EG4" in so:
            sys.stdout.write(so.split("BG4\n", 1)[1].split("EG4", 1)[0].strip() + "\n")
        else:
            sys.stdout.write(json.dumps({"rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 400), "tail": _clean(so[-400:], 400)}) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())