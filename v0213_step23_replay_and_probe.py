#!/usr/bin/env python3
"""v0.2.13 Step 2.3: pure-CPU offline P0/P2 analyze-link --baseline-segment replay + read-only 16-node idle probe."""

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

REMOTE_PY = r"""import concurrent.futures, hashlib, json, os, shutil, subprocess, sys
from pathlib import Path

cfg = json.loads(sys.argv[1])
whl = Path(cfg["whl_path"])
assert hashlib.sha256(whl.read_bytes()).hexdigest() == cfg["expected_sha"]
py_bin = cfg["python_bin"]
ov = Path(cfg["tmp_ov"])

def _ssh_argv(ip, cmd):
    return [
        "ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", "2222",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "LogLevel=ERROR",
        f"root@{ip}", cmd,
    ]

def _probe_hosts(vc_hosts):
    rt = json.loads(Path("/user/config/jobstart_hccl.json").read_bytes())
    by_rank = {int(str(d["rank_id"])): d for d in rt.get("rank_list", [])}
    node_l1 = {}
    for ni in range(len(vc_hosts)):
        d0 = by_rank.get(ni * 8)
        if d0:
            node_l1[ni] = next((str(lv.get("net_instance_id", "")) for lv in (d0.get("level_list") or []) if int(lv.get("net_layer", -1)) == 1), "")[:8]
    my_host = os.uname().nodename.split(".")[0]
    code = (
        "import json, os, subprocess\n"
        "from pathlib import Path\n"
        "smi=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=10).stdout\n"
        "idle=sum(1 for l in smi.splitlines() if 'No running processes found in NPU' in l)\n"
        "me=os.getpid(); left=[]\n"
        "for pid in os.listdir('/proc'):\n"
        "  if not pid.isdigit() or int(pid)==me: continue\n"
        "  try: c=open(f'/proc/{pid}/cmdline','rb').read().replace(b'\\x00',b' ').decode('utf-8','replace')\n"
        "  except OSError: continue\n"
        "  if any(k in c for k in ('pretrain_omni','torchrun','launch_omni_')): left.append(int(pid))\n"
        "tl=sum(1 for root in Path('/tmp').glob('tilexr-link-*') for p in root.rglob('*') if p.is_file())\n"
        "print('BP'); print(json.dumps({'host':os.uname().nodename.split('.')[0],'idle':idle,'leftover':left,'tmp_link_count':tl})); print('EP')\n"
    )
    def one(it):
        idx, h = it
        av = ["python3", "-B", "-"] if (idx == 0 or h.split(".")[0] == my_host) else _ssh_argv(h, "python3 -B -")
        try:
            r = subprocess.run(av, input=code, capture_output=True, text=True, timeout=25)
            so = (r.stdout or "").replace("\r", "")
            if "BP\n" in so and "EP" in so:
                d = json.loads(so.split("BP\n", 1)[1].split("EP", 1)[0].strip())
                return str(idx), {"ok": True, "l1": node_l1.get(idx, ""), "idle": d["idle"], "left": len(d["leftover"]), "tl": d["tmp_link_count"]}
        except Exception as exc:
            return str(idx), {"ok": False, "l1": node_l1.get(idx, ""), "err": str(exc)[:80]}
        return str(idx), {"ok": False, "l1": node_l1.get(idx, ""), "rc": r.returncode}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(vc_hosts))) as ex:
        return dict(ex.map(one, enumerate(vc_hosts)))

def _trim_analysis(raw_json):
    d0 = raw_json["domains"][0] if raw_json.get("domains") else {}
    an = dict(d0.get("analysis") or {})
    if isinstance(an.get("suspects"), list):
        an["suspects"] = [str(s)[:8] for s in an["suspects"]]
    if isinstance(an.get("direction"), dict):
        dir_c = dict(an["direction"])
        an["direction"] = dir_c
    if isinstance(an.get("slow_pairs"), list):
        an["slow_pairs_count"] = len(an["slow_pairs"])
        an["slow_pairs_sample"] = an["slow_pairs"][:10]
        an.pop("slow_pairs", None)
    if isinstance(an.get("top_slow_pairs"), list):
        an["top_slow_pairs"] = an["top_slow_pairs"][:10]
    ev = an.get("evidence")
    if isinstance(ev, dict):
        ev_c = {}
        for k, v in ev.items():
            if isinstance(v, list) and len(v) > 8:
                ev_c[k] = v[:8]
            else:
                ev_c[k] = v
        an["evidence"] = ev_c
    return {
        "status": raw_json.get("status"),
        "healthy": raw_json.get("healthy"),
        "has_baseline_arg": "baseline_segment_dir" in raw_json,
        "complete": d0.get("complete"),
        "step": d0.get("step"),
        "tier": d0.get("tier"),
        "n_present": len(d0.get("present_ranks") or []),
        "analysis": an,
    }

def _run_an(cli_exe, env_p, seg_dir, base_dir=None):
    cmd = [str(cli_exe), "analyze-link", str(seg_dir)]
    if base_dir is not None:
        cmd += ["--baseline-segment", str(base_dir)]
    r = subprocess.run(cmd, env=env_p, capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        return {"rc": r.returncode, "err": (r.stderr or "")[-240:]}
    obj = json.loads((r.stdout or "").strip())
    return {"rc": 0, **_trim_analysis(obj)}

def _find_segs(root):
    sroot = Path(root)
    if not sroot.is_dir():
        return []
    return sorted(sd for ident in sroot.iterdir() if ident.is_dir() for sd in ident.iterdir() if sd.is_dir() and list(sd.glob("host_*.link_summary.json")))

out = {"host": os.uname().nodename, "uid": os.getuid()}
try:
    if ov.exists():
        shutil.rmtree(ov)
    ov.mkdir(parents=True, exist_ok=True)
    pr = subprocess.run([py_bin, "-m", "pip", "install", "--no-deps", "--upgrade", "--target", str(ov), str(whl)], capture_output=True, text=True, timeout=120)
    out["pip_rc"] = pr.returncode
    if pr.returncode != 0:
        out["pip_err"] = (pr.stderr or "")[-240:]
        print("B23"); print(json.dumps(out)); print("E23"); sys.exit(0)
    bin_dir = ov / "bin"
    bin_dir.mkdir(exist_ok=True)
    cli_exe = bin_dir / "tilexr-straggler"
    cli_exe.write_text(f"#!{py_bin}\nimport sys\nfrom tilexr_straggler.cli import main\nraise SystemExit(main())\n", encoding="utf-8")
    cli_exe.chmod(0o755)
    env_p = dict(os.environ)
    env_p["ASCEND_VISIBLE_DEVICES"] = ""
    env_p["CUDA_VISIBLE_DEVICES"] = ""
    env_p["PYTHONPATH"] = f"{ov}:" + env_p.get("PYTHONPATH", "")
    env_p["LD_LIBRARY_PATH"] = f"{ov/'tilexr_straggler/lib'}:" + env_p.get("LD_LIBRARY_PATH", "")

    ver_r = subprocess.run([py_bin, "-B", "-c", "import importlib.metadata as md, tilexr_straggler; print(md.version('tilexr-straggler'), tilexr_straggler.__file__)"], env=env_p, capture_output=True, text=True, timeout=20)
    out["ov_ver"] = (ver_r.stdout or "").strip()

    p0_segs = _find_segs(cfg["p0_segments_root"])
    p2_segs = _find_segs(cfg["p2_segments_root"])
    out["p0_segs"] = [s.name for s in p0_segs]
    out["p2_segs"] = [s.name for s in p2_segs]

    replay = {}
    if len(p0_segs) >= 2:
        replay["p0_seg0_raw"] = _run_an(cli_exe, env_p, p0_segs[0])
        replay["p0_seg1_raw"] = _run_an(cli_exe, env_p, p0_segs[1])
        replay["p0_seg1_vs_seg0"] = _run_an(cli_exe, env_p, p0_segs[1], p0_segs[0])
    if len(p2_segs) >= 3:
        replay["p2_seg0_raw"] = _run_an(cli_exe, env_p, p2_segs[0])
        replay["p2_seg1_raw"] = _run_an(cli_exe, env_p, p2_segs[1])
        replay["p2_seg1_vs_seg0"] = _run_an(cli_exe, env_p, p2_segs[1], p2_segs[0])
        replay["p2_seg2_vs_seg0"] = _run_an(cli_exe, env_p, p2_segs[2], p2_segs[0])
    out["replay"] = replay
finally:
    shutil.rmtree(ov, ignore_errors=True)

vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
out["cluster_map"] = _probe_hosts(vc)
print("B23")
print(json.dumps(out))
print("E23")
"""


def _clean(t: object, lim: int = 300) -> str:
    s = CTRL_RE.sub("?", str(t).replace("\r\n", "\n").replace("\r", "\n"))
    return s if len(s) <= lim else s[:lim] + "...[trunc]"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text(encoding="utf-8"))
    ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
    opts = [
        "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["entry_port"])),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
        "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=30",
        "-o", "LogLevel=ERROR",
    ]
    py_bin = args["python_bin"]
    py_dir = str(Path(py_bin).parent).replace("\\", "/")
    r = subprocess.run(
        [ssh_bin, *opts, f"root@{args['entry_host']}", f"export PATH={py_dir}:$PATH; {py_bin} -B - {shlex.quote(json.dumps(args['remote_cfg']))}"],
        input=REMOTE_PY.encode("utf-8"), capture_output=True, timeout=300, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "B23\n" in so and "\nE23" in so:
        sys.stdout.write(so.split("B23\n", 1)[1].split("\nE23", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-300:], 300)}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
