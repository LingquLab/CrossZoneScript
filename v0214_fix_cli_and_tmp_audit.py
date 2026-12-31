#!/usr/bin/env python3
"""Pure-CPU direct-exec CLI audit (no bash banner) for v0.2.14 Step 2.3 compat + Case 3A 64-bucket + /tmp/tilexr-link-0 inspection."""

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

REMOTE_PY = r'''#!/usr/bin/env python3
import concurrent.futures, json, os, shlex, subprocess, sys
from pathlib import Path

cfg = json.loads(sys.argv[1])
py_bin = cfg["python_bin"]
cli_bin = str(Path(py_bin).parent / "tilexr-straggler")

def _cli(args, timeout=180):
    env = dict(os.environ)
    env["PATH"] = f"{Path(py_bin).parent}:" + env.get("PATH", "")
    env["ASCEND_VISIBLE_DEVICES"] = ""
    env["CUDA_VISIBLE_DEVICES"] = ""
    r = subprocess.run([cli_bin, *[str(a) for a in args]], env=env, capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout or ""), (r.stderr or "")

def _trim_link(obj):
    d0 = obj["domains"][0] if obj.get("domains") else {}
    an = dict(d0.get("analysis") or {})
    ev = an.get("evidence") if isinstance(an.get("evidence"), dict) else {}
    return {
        "status": obj.get("status"), "healthy": obj.get("healthy"),
        "n_domains": len(obj.get("domains") or []), "complete": d0.get("complete"),
        "n_present": len(d0.get("present_ranks") or []), "fault_class": an.get("fault_class"),
        "baseline_mode": ev.get("baseline_mode"), "slow_pairs": ev.get("slow_pairs"),
        "suspects": [str(s)[:8] for s in (an.get("suspects") or [])],
    }

def _run_suite(label, sd0, sd1, sd2=None, sd3=None, check_summ_cmd=False):
    out = {}
    rc_s, os_s, es_s = _cli(["summarize-segment", sd1], 60)
    if rc_s == 0:
        so = json.loads(os_s)
        recs = so.get("recommended_commands") or []
        cmd_ok = False
        if len(recs) >= 2:
            t0, t1 = shlex.split(recs[0]), shlex.split(recs[1])
            cmd_ok = (t0[2] == str(sd1) and t1[2] == str(sd1) and t1[t1.index("--output") + 1] == "suspect_trace.json")
        out["summ"] = {
            "rc": 0, "segment": so.get("segment"),
            "link_healthy": (so.get("link_check") or {}).get("healthy"),
            "link_domains": len(((so.get("link_check") or {}).get("domains") or [])),
            "elapsed_ms": round((so.get("elapsed_ns") or 0) / 1e6, 2),
            "n_rec_cmds": len(recs), "rec_cmds_ok": cmd_ok if check_summ_cmd else None,
        }
    else:
        out["summ"] = {"rc": rc_s, "err": es_s[-160:]}

    rc_h, os_h, es_h = _cli(["analyze-hccl", sd1, "--ranks", "0", "1", "2", "3", "4", "5", "6", "7", "--minimum-ns", "1000000", "--marker-noise-ns", "10000"], 120)
    if os_h.strip().startswith("{"):
        ho = json.loads(os_h)
        out["hccl_ranks0_7"] = {
            "rc": rc_h, "status": ho.get("status"),
            "selected_ranks": ho.get("selected_ranks"),
            "missing_clock_ranks": ho.get("missing_clock_ranks"),
            "missing_participant_groups": len([g for g in (ho.get("groups") or []) if g.get("reason") == "missing_participant"]),
            "err": es_h[-120:] if es_h else "",
        }
    else:
        out["hccl_ranks0_7"] = {"rc": rc_h, "out_head": os_h[:160], "err": es_h[-140:]}

    rc_lr, os_lr, es_lr = _cli(["analyze-link", sd1], 90)
    out["link_sd1_raw"] = {"rc": rc_lr, **(_trim_link(json.loads(os_lr)) if rc_lr == 0 else {"err": es_lr[-120:]})}
    rc_lb, os_lb, es_lb = _cli(["analyze-link", sd1, "--baseline-segment", sd0], 90)
    out["link_sd1_vs_sd0"] = {"rc": rc_lb, **(_trim_link(json.loads(os_lb)) if rc_lb == 0 else {"err": es_lb[-120:]})}
    if sd2 is not None:
        rc_l2r, os_l2r, _ = _cli(["analyze-link", sd2], 90)
        rc_l2b, os_l2b, _ = _cli(["analyze-link", sd2, "--baseline-segment", sd0], 90)
        out["link_sd2_raw"] = {"rc": rc_l2r, **(_trim_link(json.loads(os_l2r)) if rc_l2r == 0 else {})}
        out["link_sd2_vs_sd0"] = {"rc": rc_l2b, **(_trim_link(json.loads(os_l2b)) if rc_l2b == 0 else {})}
    if sd3 is not None:
        rc_l3r, os_l3r, _ = _cli(["analyze-link", sd3], 90)
        rc_l3b, os_l3b, _ = _cli(["analyze-link", sd3, "--baseline-segment", sd0], 90)
        out["link_sd3_raw"] = {"rc": rc_l3r, **(_trim_link(json.loads(os_l3r)) if rc_l3r == 0 else {})}
        out["link_sd3_vs_sd0"] = {"rc": rc_l3b, **(_trim_link(json.loads(os_l3b)) if rc_l3b == 0 else {})}
    return out

# 1) Compat v0.2.13 flat
cs = sorted(sd for ident in Path(cfg["compat_root"]).iterdir() if ident.is_dir() for sd in ident.iterdir() if sd.is_dir() and (sd / "segment.json").is_file())
compat = _run_suite("compat", cs[0], cs[1], check_summ_cmd=True)

# 2) Case 3A 64-bucket (seg1 base, seg2 target, seg3 extra)
s3a = sorted(sd for ident in Path(cfg["case3a_root"]).iterdir() if ident.is_dir() for sd in ident.iterdir() if sd.is_dir() and (sd / "segment.json").is_file())
by_n = {d.name: d for d in s3a}
case3a = _run_suite("3a", by_n["00000001"], by_n["00000002"], sd2=by_n["00000003"], check_summ_cmd=True)

# 3) Inspect /tmp/tilexr-link-0 contents on all 8 nodes (read-only)
vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
my_host = os.uname().nodename.split(".")[0]
tmp_code = (
    "import json, os\nfrom pathlib import Path\n"
    "res={}\n"
    "for pfx in ('tilexr-probe','tilexr-ctl','tilexr-topo','tilexr-link'):\n"
    "  for p in sorted(Path('/tmp').glob(pfx+'*')):\n"
    "    if p.is_dir():\n"
    "      fs=[str(x.relative_to(p)) for x in sorted(p.rglob('*'))]\n"
    "      res[p.name]={'is_dir':True,'n_entries':len(fs),'sample':fs[:6]}\n"
    "    else:\n"
    "      res[p.name]={'is_dir':False,'size':p.stat().st_size}\n"
    "print('BT'); print(json.dumps(res)); print('ET')\n"
)
def chk(it):
    idx, h = it
    av = ["python3", "-B", "-"] if (idx == 0 or h.split(".")[0] == my_host) else ["ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", "2222", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "LogLevel=ERROR", f"root@{h}", "python3 -B -"]
    r = subprocess.run(av, input=tmp_code, capture_output=True, text=True, timeout=20)
    so = (r.stdout or "").replace("\r", "")
    return str(idx), json.loads(so.split("BT\n", 1)[1].split("ET", 1)[0].strip()) if ("BT\n" in so and "ET" in so) else {"err": r.returncode}
with concurrent.futures.ThreadPoolExecutor(max_workers=len(vc)) as ex:
    tmp_audit = dict(ex.map(chk, enumerate(vc)))

print("BFA"); print(json.dumps({"compat_v0213": compat, "case3a_cli": case3a, "tmp_audit": tmp_audit})); print("EFA")
'''


def _clean(t: object, lim: int = 240) -> str:
    s = CTRL_RE.sub("?", str(t).replace("\r\n", "\n").replace("\r", "\n"))
    return s if len(s) <= lim else s[:lim] + "...[trunc]"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--args-file", required=True)
    args = json.loads(Path(ap.parse_args().args_file).read_text(encoding="utf-8"))
    ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
    opts = [
        "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["entry_port"])),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
        "-o", "LogLevel=ERROR",
    ]
    r = subprocess.run(
        [ssh_bin, *opts, f"root@{args['entry_host']}", f"{args['python_bin']} -B - {shlex.quote(json.dumps(args['remote_cfg']))}"],
        input=REMOTE_PY.encode("utf-8"), capture_output=True, timeout=300, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BFA\n" in so and "\nEFA" in so:
        sys.stdout.write(so.split("BFA\n", 1)[1].split("\nEFA", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 260)}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
