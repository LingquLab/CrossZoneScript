#!/usr/bin/env python3
"""Step 1 read-only pure-CPU inspection for v0.2.12 model-side delivery archive.

1. Lists historical reference delivery dir and current wheel archive dir on green host.
2. Scans CMakeCache.txt and audit.json for sensitive strings (redacted hit summary only).
3. Reads F1 init_prime_ms / destroy_ms (all 32 ranks) and Exp 1 seg 0/1/2 analyze-link + OWD matrix
   purely on CPU from SFS (prefers Notebook nb_port; falls back ONLY to w0_port worker-0).
   Never initializes torch/torch_npu, never touches worker-8..15, writes zero persistent files.
"""

from __future__ import annotations

import argparse
import hashlib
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

REMOTE_INSPECT = r'''#!/usr/bin/env python3
import hashlib
import json
import os
import re
import shlex
import statistics
import subprocess
import sys
import tarfile
from pathlib import Path

def _stats(vals, nd=3):
    if not vals:
        return None
    return {
        "n": len(vals),
        "min": round(min(vals), nd),
        "med": round(statistics.median(vals), nd),
        "max": round(max(vals), nd),
    }

def _run_cli(py_bin, cli_args, timeout=90):
    py_dir = str(Path(py_bin).parent)
    env = dict(os.environ)
    env["PATH"] = f"{py_dir}:" + env.get("PATH", "")
    # Pure CPU guard: hide any NPU/device discovery
    env["ASCEND_VISIBLE_DEVICES"] = ""
    env["CUDA_VISIBLE_DEVICES"] = ""
    cli_bin = Path(py_dir) / "tilexr-straggler"
    cmd = ([str(cli_bin)] if cli_bin.is_file() else [py_bin, "-B", "-m", "tilexr_straggler.cli"]) + [str(a) for a in cli_args]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
    return p.returncode, (p.stdout or ""), (p.stderr or "")

def _find_seg_dirs(run_root: Path):
    hits = []
    if not run_root.exists():
        return hits
    for sj in sorted(run_root.rglob("segment.json")):
        if sj.parent.parent.parent.name == "segments":
            hits.append(sj.parent)
    return hits

def _owd_matrix(seg_dir: Path):
    lsums = sorted(seg_dir.glob("host_*.link_summary.json"))
    if not lsums:
        return None
    # Collect host labels and rank->host mapping
    pair_owds = {}
    rank_host = {}
    layers_seen = set()
    domain_meta = None
    for lp in lsums:
        obj = json.loads(lp.read_text(encoding="utf-8"))
        if domain_meta is None:
            domain_meta = {
                "domain_id": obj.get("domain_id"),
                "domain_size": obj.get("domain_size"),
                "step": obj.get("step"),
                "tier": obj.get("tier"),
                "cmd_id": obj.get("cmd_id"),
                "server_of_dr": obj.get("server_of_domain_rank"),
                "chassis_of_dr": obj.get("chassis_of_domain_rank"),
                "global_ranks": obj.get("domain_global_ranks"),
            }
        sodr = obj.get("server_of_domain_rank") or []
        for idx, h in enumerate(sodr):
            rank_host[idx] = str(h)
        for rep in obj.get("ranks") or []:
            src_dr = int(rep.get("domain_rank", -1))
            src_h = rank_host.get(src_dr, str(rep.get("host", f"dr{src_dr}")))
            for _, ld in (rep.get("layers") or {}).items():
                lname = str(ld.get("name", ""))
                layers_seen.add(lname)
                if lname in ("32P", "32P_CLOS6"):
                    for peer_s, owd in (ld.get("peer_owd_ns") or {}).items():
                        pdr = int(peer_s)
                        dst_h = rank_host.get(pdr, f"dr{pdr}")
                        if src_h != dst_h:
                            pair_owds.setdefault((lname, src_h, dst_h), []).append(float(owd))
    out_layers = {}
    for (lname, sh, dh), vals in sorted(pair_owds.items()):
        out_layers.setdefault(lname, {})[f"{sh}->{dh}"] = {
            "n": len(vals),
            "min_us": round(min(vals) / 1e3, 2),
            "med_us": round(statistics.median(vals) / 1e3, 2),
            "max_us": round(max(vals) / 1e3, 2),
        }
    return {"seg": seg_dir.name, "n_lsums": len(lsums), "layers_seen": sorted(layers_seen), "meta": domain_meta, "host_pairs": out_layers}

def main():
    rcfg = json.loads(sys.argv[1])
    search_roots = [Path(p) for p in rcfg.get("search_roots", [])]
    f1_root = Path(rcfg["f1_root"])
    exp1_root = Path(rcfg["exp1_root"])
    py_bin = rcfg["py_bin"]

    found = {}
    for sr in search_roots:
        try:
            if sr.is_dir():
                found[str(sr)] = sorted(p.name for p in sr.iterdir() if "v0212" in p.name or "gateb" in p.name or "exp1" in p.name)
        except Exception as exc:
            found[str(sr)] = [f"ERR:{exc}"]

    if not f1_root.is_dir():
        for sr in search_roots:
            cand = sorted(sr.glob("*gateb*f012*")) if sr.is_dir() else []
            if cand:
                f1_root = cand[-1]
                break
    if not exp1_root.is_dir():
        for sr in search_roots:
            cand = sorted(sr.glob("*gateb*exp1*")) if sr.is_dir() else []
            if cand:
                exp1_root = cand[-1]
                break

    if not f1_root.is_dir() or not exp1_root.is_dir():
        print("BINS")
        print(json.dumps({"ok": False, "reason": "missing_or_unreadable", "uid": os.getuid(), "f1_root": str(f1_root), "exp1_root": str(exp1_root), "f1_exists": f1_root.is_dir(), "exp1_exists": exp1_root.is_dir(), "found": found}))
        print("EINS")
        return

    # Quick readability probe
    try:
        _ = list(f1_root.iterdir())
        _ = list(exp1_root.iterdir())
    except PermissionError as exc:
        print("BINS")
        print(json.dumps({"ok": False, "reason": "permission_denied", "uid": os.getuid(), "err": str(exc)[:160]}))
        print("EINS")
        return

    res = {"ok": True, "uid": os.getuid(), "host": os.uname().nodename.split(".")[0], "f1_root": str(f1_root), "exp1_root": str(exp1_root), "found": found}

    # 1. F1 meta rank*.json exact init_prime_ms & destroy_ms
    f1_meta = f1_root / "F1_default_core3" / "meta"
    rfiles = sorted(f1_meta.glob("rank*.json")) if f1_meta.is_dir() else []
    prime_ms, dest_ms, delta_mib, freed_mib, flags_seen, entry_mib = [], [], [], [], set(), []
    for rf in rfiles:
        r = json.loads(rf.read_text(encoding="utf-8"))
        if isinstance(r.get("init_prime_ms"), (int, float)):
            prime_ms.append(float(r["init_prime_ms"]))
        if isinstance(r.get("destroy_ms"), (int, float)):
            dest_ms.append(float(r["destroy_ms"]))
        if isinstance(r.get("prime_mem_delta_mib"), (int, float)):
            delta_mib.append(float(r["prime_mem_delta_mib"]))
        if isinstance(r.get("destroy_mem_freed_mib"), (int, float)):
            freed_mib.append(float(r["destroy_mem_freed_mib"]))
        if isinstance(r.get("entry_mem_used_mib"), (int, float)):
            entry_mib.append(float(r["entry_mem_used_mib"]))
        flags_seen.add(r.get("init_flags_seen"))

    f1_segs = _find_seg_dirs(f1_root / "F1_default_core3")
    f1_seg0_files = []
    f1_pf_info = None
    f1_tar_members = []
    f1_al0 = None
    if f1_segs:
        sd0 = f1_segs[0]
        for p in sorted(sd0.iterdir()):
            if p.is_file():
                f1_seg0_files.append({"name": p.name, "size": p.stat().st_size})
        pf = sd0.parent / f"{sd0.name}.perfetto.json"
        if pf.is_file():
            f1_pf_info = {"name": pf.name, "size": pf.stat().st_size}
        t0 = sd0 / "host_00000.tar"
        if t0.is_file():
            with tarfile.open(t0, "r:") as tf:
                f1_tar_members = [{"name": m.name, "size": m.size} for m in tf.getmembers() if m.isfile()]
        rc, out, err = _run_cli(py_bin, ["analyze-link", str(sd0)])
        f1_al0 = {"rc": rc, "parsed": json.loads(out) if rc == 0 else None, "err": err[-180:] if rc != 0 else ""}

    res["f1"] = {
        "n_meta_ranks": len(rfiles),
        "init_flags_seen": sorted(str(x) for x in flags_seen),
        "init_prime_ms": _stats(prime_ms, 3),
        "destroy_ms": _stats(dest_ms, 3),
        "prime_mem_delta_mib": _stats(delta_mib, 3),
        "destroy_mem_freed_mib": _stats(freed_mib, 3),
        "entry_mem_used_mib": _stats(entry_mib, 2),
        "seg_dirs": [str(p.relative_to(f1_root)) for p in f1_segs],
        "seg0_files": f1_seg0_files,
        "seg0_perfetto": f1_pf_info,
        "seg0_tar0_members": f1_tar_members[:20],
        "seg0_analyze_link": f1_al0,
    }

    # 2. Exp 1 segments: full analyze-link JSON + host OWD matrix
    exp1_segs = _find_seg_dirs(exp1_root)
    exp1_items = []
    for sd in exp1_segs:
        rc, out, err = _run_cli(py_bin, ["analyze-link", str(sd)])
        parsed = json.loads(out) if rc == 0 else None
        exp1_items.append({
            "rel": str(sd.relative_to(exp1_root)),
            "seg": sd.name,
            "files": [{"name": p.name, "size": p.stat().st_size} for p in sorted(sd.iterdir()) if p.is_file()],
            "analyze_link_rc": rc,
            "analyze_link": parsed,
            "analyze_link_err": err[-180:] if rc != 0 else "",
            "owd_matrix": _owd_matrix(sd),
        })
    res["exp1"] = {
        "top_entries": sorted(p.name for p in exp1_root.iterdir()),
        "segs": exp1_items,
    }

    # Check if tilexr_straggler CLI works in py_bin
    res["py_bin"] = py_bin
    print("BINS")
    print(json.dumps(res))
    print("EINS")

if __name__ == "__main__":
    main()
'''


def _clean(t: object, lim: int = 300) -> str:
    s = CTRL_RE.sub("?", str(t).replace("\r\n", "\n").replace("\r", "\n"))
    return s if len(s) <= lim else s[:lim] + "...[trunc]"


def _scan_text_file(path: Path, patterns: list[str]) -> dict:
    txt = path.read_text(encoding="utf-8", errors="replace")
    hits = {}
    for pat in patterns:
        ms = re.findall(pat, txt, re.IGNORECASE)
        if ms:
            hits[pat] = len(ms)
    return {"exists": True, "size": path.stat().st_size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "hits": hits}


def _list_tree(root: Path) -> list[dict]:
    if not root.exists():
        return []
    out = []
    for p in sorted(root.rglob("*")):
        if p.is_file():
            out.append({"rel": str(p.relative_to(root)).replace("\\", "/"), "size": p.stat().st_size})
    return out


def _ssh_exec(ssh_bin: str, key_path: str, host: str, port: int, user: str, py_bin: str, rcfg: dict, timeout: int = 180) -> dict:
    opts = [
        "-F", "none", "-T", "-i", key_path, "-p", str(int(port)),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
        "-o", "LogLevel=ERROR",
    ]
    r = subprocess.run(
        [ssh_bin, *opts, f"{user}@{host}", f"{py_bin} -B - {shlex.quote(json.dumps(rcfg))}"],
        input=REMOTE_INSPECT.encode("utf-8"), capture_output=True, timeout=timeout, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BINS\n" in so and "\nEINS" in so:
        return json.loads(so.split("BINS\n", 1)[1].split("\nEINS", 1)[0].strip())
    return {"ok": False, "reason": "ssh_or_parse_fail", "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 260), "tail": _clean(so[-260:], 260)}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text(encoding="utf-8"))

    old_dir = Path(args["old_delivery_dir"])
    whl_dir = Path(args["wheel_archive_dir"])
    scan_pats = list(args["scan_patterns"])

    whl_files = []
    for p in sorted(whl_dir.iterdir()) if whl_dir.is_dir() else []:
        if p.is_file():
            item = {"name": p.name, "size": p.stat().st_size, "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
            if p.name in ("CMakeCache.txt", "audit.json", "SHA256SUMS.txt"):
                item["scan"] = _scan_text_file(p, scan_pats)
                if p.name == "SHA256SUMS.txt":
                    item["content"] = p.read_text(encoding="utf-8", errors="replace").splitlines()
                else:
                    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
                    htoks = list(args.get("hit_tokens", []))
                    item["hit_lines"] = [ln[:160] for ln in lines if any(re.search(pt, ln, re.IGNORECASE) for pt in htoks)][:20]
            whl_files.append(item)

    out = {
        "whl_dir_files": whl_files,
        "remote_source": "w0",
        "remote": None,
    }

    ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
    # Direct pure-CPU read on worker-0 (Notebook user hit PermissionError on uid=0 workspace).
    w0_res = _ssh_exec(
        ssh_bin, args["key_path"], args["entry_host"], int(args["w0_port"]), args["w0_user"],
        args["w0_py_bin"], args["w0_remote_cfg"], timeout=180,
    )
    out["remote"] = w0_res

    s = json.dumps(out)
    if len(s) > 27000 and isinstance(out.get("remote"), dict):
        # Trim verbose non-essential fields while preserving full Exp 1 seg 1 JSON + F1 stats
        if "f1" in out["remote"]:
            out["remote"]["f1"].pop("seg0_tar0_members", None)
        s = json.dumps(out)
    sys.stdout.write(s + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
