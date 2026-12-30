#!/usr/bin/env python3
"""Stage v0.2.13 green delivery 02_ (untouched whl + redacted audit/CMakeCache), reused 03_/04_, and pure-CPU 04_/F1_healthy_64p_v0213/."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import warnings

warnings.simplefilter("ignore")
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

REMOTE_EX = r'''#!/usr/bin/env python3
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

def _find_segs(sroot: Path):
    if not sroot.is_dir():
        return []
    return sorted(
        sd for ident in sroot.iterdir() if ident.is_dir()
        for sd in ident.iterdir() if sd.is_dir() and (sd / "segment.json").is_file()
    )

def _extract_clock_rank0(tar_path: Path) -> bytes:
    with tarfile.open(tar_path, "r:") as tf:
        for m in tf.getmembers():
            if m.isfile() and m.name.endswith("rank0/clock.json"):
                return tf.extractfile(m).read()
    raise FileNotFoundError("rank0/clock.json missing")

def main():
    rcfg = json.loads(sys.argv[1])
    sroot = Path(rcfg["segments_root"])
    py_bin = rcfg["py_bin"]
    whl = Path(rcfg["whl_path"])
    ov = Path(rcfg["tmp_ov"])

    segs = _find_segs(sroot)
    if len(segs) < 2:
        sys.stderr.write(f"expected >=2 segments under {sroot}, got {len(segs)}\n")
        sys.exit(2)
    sd0, sd1 = segs[0], segs[1]

    # Check read access cleanly before any pip work
    _ = (sd1 / "segment.json").read_bytes()
    _ = (sd1 / "host_00000.node_summary.json").read_bytes()
    _ = (sd1 / "host_00000.link_summary.json").read_bytes()
    clock_b = _extract_clock_rank0(sd1 / "host_00000.tar")

    try:
        if ov.exists():
            shutil.rmtree(ov)
        ov.mkdir(parents=True, exist_ok=True)
        pr = subprocess.run(
            [py_bin, "-m", "pip", "install", "--no-deps", "--upgrade", "--target", str(ov), str(whl)],
            capture_output=True, text=True, timeout=120,
        )
        assert pr.returncode == 0, f"pip failed: {(pr.stderr or '')[-200:]}"
        bin_dir = ov / "bin"
        bin_dir.mkdir(exist_ok=True)
        cli_exe = bin_dir / "tilexr-straggler"
        cli_exe.write_text(f"#!{py_bin}\nimport sys\nfrom tilexr_straggler.cli import main\nraise SystemExit(main())\n", encoding="utf-8")
        cli_exe.chmod(0o755)
        env = dict(os.environ)
        env["ASCEND_VISIBLE_DEVICES"] = ""
        env["CUDA_VISIBLE_DEVICES"] = ""
        env["PYTHONPATH"] = f"{ov}:" + env.get("PYTHONPATH", "")
        env["LD_LIBRARY_PATH"] = f"{ov/'tilexr_straggler/lib'}:" + env.get("LD_LIBRARY_PATH", "")
        r = subprocess.run(
            [str(cli_exe), "analyze-link", str(sd1), "--baseline-segment", str(sd0)],
            capture_output=True, text=True, timeout=90, env=env,
        )
        assert r.returncode == 0, f"analyze-link failed: {(r.stderr or '')[-240:]}"
        al_bytes = r.stdout.encode("utf-8")
    finally:
        shutil.rmtree(ov, ignore_errors=True)

    payloads = {
        "F1_healthy_64p_v0213/segment.json": (sd1 / "segment.json").read_bytes(),
        "F1_healthy_64p_v0213/clock_rank0.json": clock_b,
        "F1_healthy_64p_v0213/host_00000.node_summary.json": (sd1 / "host_00000.node_summary.json").read_bytes(),
        "F1_healthy_64p_v0213/host_00000.link_summary.json": (sd1 / "host_00000.link_summary.json").read_bytes(),
        "F1_healthy_64p_v0213/analyze_link_seg1_vs_seg0_baseline.json": al_bytes,
    }
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", compresslevel=6) as tf:
        for name, data in payloads.items():
            ti = tarfile.TarInfo(name=name)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
    sys.stdout.buffer.write(b"BT13\n")
    sys.stdout.buffer.write(buf.getvalue())
    sys.stdout.buffer.write(b"\nET13\n")
    sys.stdout.buffer.flush()

if __name__ == "__main__":
    main()
'''


def _san_txt(txt: str, rules: list[list[str]]) -> str:
    for pat, rep in rules:
        txt = re.sub(pat, rep, txt, flags=re.IGNORECASE)
    return txt


def _san_obj(obj, rules: list[list[str]]):
    if isinstance(obj, str):
        return _san_txt(obj, rules)
    if isinstance(obj, list):
        return [_san_obj(x, rules) for x in obj]
    if isinstance(obj, dict):
        return {_san_txt(str(k), rules): _san_obj(v, rules) for k, v in obj.items()}
    return obj


def _scan_obj(obj, pats: list[str], hits: dict):
    if isinstance(obj, str):
        for pt in pats:
            ms = re.findall(pt, obj, re.IGNORECASE)
            if ms:
                hits[pt] = hits.get(pt, 0) + len(ms)
    elif isinstance(obj, list):
        for x in obj:
            _scan_obj(x, pats, hits)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            _scan_obj(str(k), pats, hits)
            _scan_obj(v, pats, hits)


def _scan_txt(txt: str, pats: list[str]) -> dict:
    hits = {}
    for pt in pats:
        ms = re.findall(pt, txt, re.IGNORECASE)
        if ms:
            hits[pt] = len(ms)
    return hits


def _clean(t: object, lim: int = 260) -> str:
    s = CTRL_RE.sub("?", str(t).replace("\r\n", "\n").replace("\r", "\n"))
    return s if len(s) <= lim else s[:lim] + "...[trunc]"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--args-file", required=True)
    args = json.loads(Path(ap.parse_args().args_file).read_text(encoding="utf-8"))

    dst_root = Path(args["dst_root"])
    old_root = Path(args["old_v0212_root"])
    whl_src_dir = Path(args["whl_src_dir"])
    whl_name = args["whl_name"]
    exp_whl_sha = args["expected_whl_sha"]
    exp_whl_size = int(args["expected_whl_size"])
    d02_name = args["dir02_name"]
    d03_name = args["dir03_name"]
    d04_name = args["dir04_name"]
    rules = args["rep_rules"]
    pats = args["scan_patterns"]

    d01 = dst_root / args["dir01_name"]
    d02 = dst_root / d02_name
    d03 = dst_root / d03_name
    d04 = dst_root / d04_name
    for d in (d01, d02, d03, d04):
        d.mkdir(parents=True, exist_ok=True)

    # 1) 02_: copy untouched wheel + sanitize audit.json & CMakeCache.txt + SHA256SUMS.txt
    w_src = whl_src_dir / whl_name
    w_raw = w_src.read_bytes()
    w_sha = hashlib.sha256(w_raw).hexdigest()
    assert len(w_raw) == exp_whl_size and w_sha == exp_whl_sha, f"wheel mismatch: {len(w_raw)} {w_sha}"
    w_dst = d02 / whl_name
    shutil.copy2(w_src, w_dst)
    assert hashlib.sha256(w_dst.read_bytes()).hexdigest() == exp_whl_sha

    orig_02 = {}
    san_02 = {}
    for fn in ("audit.json", "CMakeCache.txt"):
        raw = (whl_src_dir / fn).read_bytes()
        orig_02[fn] = {"size": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
        txt = raw.decode("utf-8", "replace")
        if fn.endswith(".json"):
            obj = _san_obj(json.loads(txt), rules)
            # Strip non-essential local/remote build path fields if any remain
            hits = {}
            _scan_obj(obj, pats, hits)
            out_bytes = (json.dumps(obj, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
            json.loads(out_bytes.decode("utf-8"))
        else:
            out_txt = _san_txt(txt, rules)
            hits = _scan_txt(out_txt, pats)
            out_bytes = out_txt.encode("utf-8")
        (d02 / fn).write_bytes(out_bytes)
        san_02[fn] = {"size": len(out_bytes), "sha256": hashlib.sha256(out_bytes).hexdigest(), "hits": hits}

    d02_lines = []
    for fn in sorted((whl_name, "CMakeCache.txt", "audit.json")):
        b = (d02 / fn).read_bytes()
        d02_lines.append(f"{hashlib.sha256(b).hexdigest()}  {fn}")
    d02_sums_b = ("\n".join(d02_lines) + "\n").encode("utf-8")
    (d02 / "SHA256SUMS.txt").write_bytes(d02_sums_b)

    # 2) 03_: copy 3 already-redacted reports from v0.2.12 archive (leave v0.2.12 untouched)
    copied_03 = []
    for fn in args["reuse_03_files"]:
        src_f = old_root / d03_name / fn
        assert src_f.is_file(), f"missing reused 03 file: {src_f}"
        dst_f = d03 / fn
        shutil.copy2(src_f, dst_f)
        b = dst_f.read_bytes()
        copied_03.append({"name": fn, "size": len(b), "sha256": hashlib.sha256(b).hexdigest()})

    # 3) 04_: copy F1_healthy_32p & Exp1_slow_link_hit_32p from v0.2.12 archive
    copied_04 = {}
    for sub in args["reuse_04_dirs"]:
        src_d = old_root / d04_name / sub
        assert src_d.is_dir(), f"missing reused 04 dir: {src_d}"
        dst_d = d04 / sub
        if dst_d.exists():
            shutil.rmtree(dst_d)
        shutil.copytree(src_d, dst_d)
        copied_04[sub] = sorted(p.name for p in dst_d.iterdir() if p.is_file())

    # 4) 04_/F1_healthy_64p_v0213/: pure CPU extract via Notebook first (no training-job login)
    ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
    opts = [
        "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["peer_port"])),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
        "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=20",
        "-o", "LogLevel=ERROR",
    ]
    py_bin = args["python_bin"]
    r = subprocess.run(
        [ssh_bin, *opts, f"{args['peer_user']}@{args['entry_host']}", f"{py_bin} -B - {shlex.quote(json.dumps(args['remote_cfg']))}"],
        input=REMOTE_EX.encode("utf-8"), capture_output=True, timeout=240, creationflags=NO_WIN,
    )
    so = r.stdout
    b_idx = so.find(b"BT13\n")
    e_idx = so.rfind(b"\nET13")
    if r.returncode != 0 or b_idx < 0 or e_idx <= b_idx:
        sys.stdout.write(json.dumps({
            "ok": False,
            "stage": "remote_extract",
            "rc": r.returncode,
            "peer_port_used": "primary",
            "err": _clean(r.stderr.decode("utf-8", "replace"), 360),
            "tail": _clean(so[-260:].decode("utf-8", "replace"), 260),
            "orig_02": orig_02,
            "san_02": san_02,
            "copied_03": copied_03,
            "copied_04": copied_04,
        }, ensure_ascii=True) + "\n")
        return 0

    tgz_bytes = so[b_idx + 5:e_idx]
    staged_64 = []
    with tarfile.open(fileobj=io.BytesIO(tgz_bytes), mode="r:gz") as tf:
        for m in tf.getmembers():
            if not m.isfile():
                continue
            raw = tf.extractfile(m).read()
            txt = raw.decode("utf-8")
            obj = _san_obj(json.loads(txt), rules)
            hits = {}
            _scan_obj(obj, pats, hits)
            out_b = (json.dumps(obj, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
            json.loads(out_b.decode("utf-8"))
            out_p = d04 / m.name
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_bytes(out_b)
            entry = {"rel": m.name, "size": len(out_b), "sha256": hashlib.sha256(out_b).hexdigest(), "hits": hits}
            if m.name.endswith("clock_rank0.json"):
                entry["last_segment"] = obj.get("last_segment")
            elif m.name.endswith("analyze_link_seg1_vs_seg0_baseline.json"):
                entry["healthy"] = obj.get("healthy")
                entry["baseline_mode"] = ((obj.get("domains") or [{}])[0].get("analysis") or {}).get("evidence", {}).get("baseline_mode")
            staged_64.append(entry)

    sys.stdout.write(json.dumps({
        "ok": True,
        "whl_size": len(w_raw),
        "whl_sha256": w_sha,
        "orig_02": orig_02,
        "san_02": san_02,
        "d02_sums_sha256": hashlib.sha256(d02_sums_b).hexdigest(),
        "copied_03": copied_03,
        "copied_04": copied_04,
        "staged_64_v0213": staged_64,
    }, ensure_ascii=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
