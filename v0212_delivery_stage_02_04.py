#!/usr/bin/env python3
"""Stage 02_ (sanitized audit files + untouched wheel) and 04_ (pure-CPU extracted & sanitized samples)."""

from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import io
import json
from pathlib import Path
import re
import shlex
import shutil
import statistics
import subprocess
import sys
import tarfile
import warnings

warnings.simplefilter("ignore")
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

REMOTE_EXTRACT = r'''#!/usr/bin/env python3
import base64
import gzip
import io
import json
import os
import statistics
import subprocess
import sys
import tarfile
from pathlib import Path

def _run_cli(py_bin, cli_args, timeout=180):
    py_dir = str(Path(py_bin).parent)
    env = dict(os.environ)
    env["PATH"] = f"{py_dir}:" + env.get("PATH", "")
    env["ASCEND_VISIBLE_DEVICES"] = ""
    env["CUDA_VISIBLE_DEVICES"] = ""
    cli_bin = Path(py_dir) / "tilexr-straggler"
    cmd = ([str(cli_bin)] if cli_bin.is_file() else [py_bin, "-B", "-m", "tilexr_straggler.cli"]) + [str(a) for a in cli_args]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
    return p.returncode, (p.stdout or ""), (p.stderr or "")

def _find_segs(root: Path):
    return sorted(sj.parent for sj in root.rglob("segment.json") if sj.parent.parent.parent.name == "segments")

def _extract_clock_rank0(tar_path: Path) -> bytes:
    with tarfile.open(tar_path, "r:") as tf:
        for m in tf.getmembers():
            if m.isfile() and m.name.endswith("rank0/clock.json"):
                return tf.extractfile(m).read()
    raise FileNotFoundError("rank0/clock.json not found in host_00000.tar")

def _owd_matrix(seg_dir: Path):
    pair_owds = {}
    rank_host = {}
    step = None
    tier = None
    for lp in sorted(seg_dir.glob("host_*.link_summary.json")):
        obj = json.loads(lp.read_text(encoding="utf-8"))
        step = obj.get("step")
        tier = obj.get("tier")
        for idx, h in enumerate(obj.get("server_of_domain_rank") or []):
            rank_host[idx] = str(h)
        for rep in obj.get("ranks") or []:
            src_dr = int(rep.get("domain_rank", -1))
            src_h = rank_host.get(src_dr, str(rep.get("host", f"dr{src_dr}")))
            for _, ld in (rep.get("layers") or {}).items():
                if str(ld.get("name", "")) == "32P":
                    for peer_s, owd in (ld.get("peer_owd_ns") or {}).items():
                        dst_h = rank_host.get(int(peer_s), f"dr{peer_s}")
                        if src_h != dst_h:
                            pair_owds.setdefault(f"{src_h}->{dst_h}", []).append(float(owd))
    out = {}
    for k, vals in sorted(pair_owds.items()):
        out[k] = {
            "n": len(vals),
            "min_ns": round(min(vals), 1),
            "med_ns": round(statistics.median(vals), 1),
            "max_ns": round(max(vals), 1),
            "med_us": round(statistics.median(vals) / 1e3, 2),
        }
    return {"seg": seg_dir.name, "step": step, "tier": tier, "host_pairs_32p": out}

def main():
    rcfg = json.loads(sys.argv[1])
    f1_root = Path(rcfg["f1_root"])
    exp1_root = Path(rcfg["exp1_root"])
    py_bin = rcfg["py_bin"]

    f1_sd0 = _find_segs(f1_root / "F1_default_core3")[0]
    exp1_segs = {p.name: p for p in _find_segs(exp1_root)}

    # Pure CPU CLI analyses (zero NPU, zero temp files written to SFS or /tmp)
    rc_fh, out_fh, err_fh = _run_cli(py_bin, ["analyze-hccl", "--minimum-ns", "1000000", "--marker-noise-ns", "10000", str(f1_sd0)], timeout=240)
    assert rc_fh == 0, f"f1 analyze-hccl failed: {err_fh[-200:]}"
    rc_fl, out_fl, err_fl = _run_cli(py_bin, ["analyze-link", str(f1_sd0)], timeout=60)
    assert rc_fl == 0, f"f1 analyze-link failed: {err_fl[-200:]}"

    exp1_al = {}
    exp1_mat = {}
    for seg_name in ("00000000", "00000001", "00000002"):
        sd = exp1_segs[seg_name]
        rc_a, out_a, err_a = _run_cli(py_bin, ["analyze-link", str(sd)], timeout=60)
        assert rc_a == 0, f"exp1 {seg_name} analyze-link failed: {err_a[-200:]}"
        exp1_al[seg_name] = json.loads(out_a)
        exp1_mat[seg_name] = _owd_matrix(sd)

    # Build delta summary across seg0 -> seg1 -> seg2
    p0 = exp1_mat["00000000"]["host_pairs_32p"]
    p1 = exp1_mat["00000001"]["host_pairs_32p"]
    p2 = exp1_mat["00000002"]["host_pairs_32p"]
    deltas = {}
    for k in sorted(set(p0) & set(p1) & set(p2)):
        m0, m1, m2 = p0[k]["med_us"], p1[k]["med_us"], p2[k]["med_us"]
        deltas[k] = {
            "seg0_med_us": m0,
            "seg1_med_us": m1,
            "seg2_med_us": m2,
            "seg1_vs_seg0_us": round(m1 - m0, 2),
            "seg1_vs_seg0_pct": round((m1 - m0) / m0 * 100.0, 2) if m0 else None,
            "seg2_vs_seg0_us": round(m2 - m0, 2),
        }
    exp1_summary = {
        "schema": "tilexr_exp1_owd_matrix_summary.v1",
        "description": "32P inter-host OWD matrix across seg0 (baseline), seg1 (preempt hog injected), seg2 (recovered)",
        "seg1_analysis_evidence": exp1_al["00000001"]["domains"][0]["analysis"]["evidence"],
        "seg1_suspects": exp1_al["00000001"]["domains"][0]["analysis"]["suspects"],
        "segments": exp1_mat,
        "deltas_seg0_to_seg2": deltas,
    }

    # Build in-memory tar.gz bundle streamed directly to green host stdout (zero remote temp files!)
    pf_path = f1_sd0.parent / f"{f1_sd0.name}.perfetto.json"
    assert pf_path.is_file(), f"missing perfetto: {pf_path}"

    payloads = {
        "F1_healthy_32p/segment.json": (f1_sd0 / "segment.json").read_bytes(),
        "F1_healthy_32p/host_00000.node_summary.json": (f1_sd0 / "host_00000.node_summary.json").read_bytes(),
        "F1_healthy_32p/host_00000.link_summary.json": (f1_sd0 / "host_00000.link_summary.json").read_bytes(),
        "F1_healthy_32p/clock_rank0.json": _extract_clock_rank0(f1_sd0 / "host_00000.tar"),
        "F1_healthy_32p/analyze_hccl_seg0.json": out_fh.encode("utf-8"),
        "F1_healthy_32p/analyze_link_seg0.json": out_fl.encode("utf-8"),
        "F1_healthy_32p/seg0.trace.json": pf_path.read_bytes(),
        "Exp1_slow_link_hit_32p/analyze_link_seg0_healthy.json": json.dumps(exp1_al["00000000"], indent=2).encode("utf-8"),
        "Exp1_slow_link_hit_32p/analyze_link_seg1_preempt_hit.json": json.dumps(exp1_al["00000001"], indent=2).encode("utf-8"),
        "Exp1_slow_link_hit_32p/analyze_link_seg2_recovered.json": json.dumps(exp1_al["00000002"], indent=2).encode("utf-8"),
        "Exp1_slow_link_hit_32p/exp1_owd_matrix_summary.json": json.dumps(exp1_summary, indent=2).encode("utf-8"),
    }

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", compresslevel=6) as tf:
        for name, data in payloads.items():
            ti = tarfile.TarInfo(name=name)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
    sys.stdout.buffer.write(b"BTAR\n")
    sys.stdout.buffer.write(buf.getvalue())
    sys.stdout.buffer.write(b"\nETAR\n")
    sys.stdout.buffer.flush()

if __name__ == "__main__":
    main()
'''


def _sanitize_text(txt: str, rep_rules: list[list[str]]) -> str:
    out = txt
    for pat, rep in rep_rules:
        out = re.sub(pat, rep, out, flags=re.IGNORECASE)
    return out


def _sanitize_obj(obj, rep_rules: list[list[str]]):
    if isinstance(obj, str):
        return _sanitize_text(obj, rep_rules)
    if isinstance(obj, list):
        return [_sanitize_obj(x, rep_rules) for x in obj]
    if isinstance(obj, dict):
        return {_sanitize_text(str(k), rep_rules): _sanitize_obj(v, rep_rules) for k, v in obj.items()}
    return obj


def _scan_strings_in_obj(obj, scan_pats: list[str], hits: dict):
    if isinstance(obj, str):
        for pat in scan_pats:
            ms = re.findall(pat, obj, re.IGNORECASE)
            if ms:
                hits[pat] = hits.get(pat, 0) + len(ms)
    elif isinstance(obj, list):
        for x in obj:
            _scan_strings_in_obj(x, scan_pats, hits)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            _scan_strings_in_obj(str(k), scan_pats, hits)
            _scan_strings_in_obj(v, scan_pats, hits)


def _scan_text(txt: str, scan_pats: list[str]) -> dict:
    hits = {}
    for pat in scan_pats:
        ms = re.findall(pat, txt, re.IGNORECASE)
        if ms:
            hits[pat] = len(ms)
    return hits


def _clean(t: object, lim: int = 300) -> str:
    s = CTRL_RE.sub("?", str(t).replace("\r\n", "\n").replace("\r", "\n"))
    return s if len(s) <= lim else s[:lim] + "...[trunc]"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text(encoding="utf-8"))

    dst_root = Path(args["dst_root"])
    whl_dir = Path(args["wheel_archive_dir"])
    rep_rules = args["rep_rules"]
    scan_pats = args["scan_patterns"]

    # 1. Stage 02_
    d02 = dst_root / args["dir02_name"]
    d02.mkdir(parents=True, exist_ok=True)
    whl_name = "tilexr_straggler-0.2.12-py3-none-linux_aarch64.whl"
    whl_dst = d02 / whl_name
    shutil.copy2(whl_dir / whl_name, whl_dst)
    whl_sha = hashlib.sha256(whl_dst.read_bytes()).hexdigest()
    assert whl_sha == args["expected_whl_sha"], f"wheel sha mismatch: {whl_sha}"

    orig_02 = {}
    d02_rows = []
    d02_scans = {}
    for fn in ("audit.json", "CMakeCache.txt"):
        raw = (whl_dir / fn).read_bytes()
        orig_02[fn] = {"size": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
        if fn.endswith(".json"):
            obj02 = _sanitize_obj(json.loads(raw.decode("utf-8")), rep_rules)
            sh = {}
            _scan_strings_in_obj(obj02, scan_pats, sh)
            assert not sh, f"02_ redaction leftover in {fn}: {sh}"
            san = json.dumps(obj02, indent=2, ensure_ascii=False) + "\n"
        else:
            san = _sanitize_text(raw.decode("utf-8"), rep_rules)
            sh = _scan_text(san, scan_pats)
            assert not sh, f"02_ redaction leftover in {fn}: {sh}"
        (d02 / fn).write_text(san, encoding="utf-8")
        d02_scans[fn] = {"hits": sh, "size": len(san.encode("utf-8")), "sha256": hashlib.sha256(san.encode("utf-8")).hexdigest()}
    for fn in ("CMakeCache.txt", "audit.json", whl_name):
        h = hashlib.sha256((d02 / fn).read_bytes()).hexdigest()
        d02_rows.append(f"{h}  {fn}")
    (d02 / "SHA256SUMS.txt").write_text("\n".join(d02_rows) + "\n", encoding="utf-8")

    # 2. Stream pure-CPU 04_ tar.gz from w0 (never touches worker-8..15, zero remote temp files)
    ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
    opts = [
        "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["w0_port"])),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
        "-o", "LogLevel=ERROR",
    ]
    py_bin = args["w0_py_bin"]
    r = subprocess.run(
        [ssh_bin, *opts, f"{args['w0_user']}@{args['entry_host']}", f"{py_bin} -B - {shlex.quote(json.dumps(args['w0_remote_cfg']))}"],
        input=REMOTE_EXTRACT.encode("utf-8"), capture_output=True, timeout=360, creationflags=NO_WIN,
    )
    so = r.stdout
    b_idx = so.find(b"BTAR\n")
    e_idx = so.rfind(b"\nETAR\n")
    if r.returncode != 0 or b_idx < 0 or e_idx <= b_idx:
        sys.stdout.write(json.dumps({"ok": False, "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 350)}) + "\n")
        return 0
    tgz = so[b_idx + 5:e_idx]

    d04 = dst_root / args["dir04_name"]
    d04.mkdir(parents=True, exist_ok=True)
    staged_04 = []
    with tarfile.open(fileobj=io.BytesIO(tgz), mode="r:gz") as tf:
        for m in tf.getmembers():
            if not m.isfile():
                continue
            raw = tf.extractfile(m).read()
            obj = _sanitize_obj(json.loads(raw.decode("utf-8")), rep_rules)
            sh = {}
            _scan_strings_in_obj(obj, scan_pats, sh)
            assert not sh, f"04_ redaction leftover in {m.name}: {sh}"
            if m.name.endswith("seg0.trace.json"):
                san_bytes = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                gz_bytes = gzip.compress(san_bytes, compresslevel=9)
                assert isinstance(json.loads(gzip.decompress(gz_bytes).decode("utf-8")), dict)
                out_p = d04 / (m.name + ".gz")
                out_p.parent.mkdir(parents=True, exist_ok=True)
                out_p.write_bytes(gz_bytes)
                staged_04.append({"rel": m.name + ".gz", "raw_size": len(raw), "size": len(gz_bytes), "sha256": hashlib.sha256(gz_bytes).hexdigest(), "events": len(obj.get("traceEvents", [])), "hits": sh})
            else:
                out_bytes = (json.dumps(obj, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
                out_p = d04 / m.name
                out_p.parent.mkdir(parents=True, exist_ok=True)
                out_p.write_bytes(out_bytes)
                staged_04.append({"rel": m.name, "size": len(out_bytes), "sha256": hashlib.sha256(out_bytes).hexdigest(), "hits": sh})

    sys.stdout.write(json.dumps({
        "ok": True,
        "whl_sha256": whl_sha,
        "orig_02_archive": orig_02,
        "sanitized_02": d02_scans,
        "d02_sums_sha256": hashlib.sha256((d02 / "SHA256SUMS.txt").read_bytes()).hexdigest(),
        "staged_04": staged_04,
    }) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
