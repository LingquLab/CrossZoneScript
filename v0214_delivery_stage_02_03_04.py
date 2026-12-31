#!/usr/bin/env python3
"""Stage v0.2.14 green delivery 02_ (untouched whl + redacted audit/CMakeCache), reused 03_/04_, and pure-CPU 04_/F1_healthy_64p_v0214_bucket64/."""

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
import subprocess
import sys
import tarfile
from pathlib import Path

def _find_segs(sroot: Path):
    return sorted(
        sd for ident in sroot.iterdir() if ident.is_dir()
        for sd in ident.iterdir() if sd.is_dir() and (sd / "segment.json").is_file()
    )

def _extract_clock_rank0(seg_dir: Path) -> bytes:
    for tar_path in sorted(seg_dir.glob("b*/host_*.tar")):
        with tarfile.open(tar_path, "r:") as tf:
            for m in tf.getmembers():
                if m.isfile() and m.name.endswith("rank0/clock.json"):
                    return tf.extractfile(m).read()
    # Fallback: first clock.json in b00/host_00000.tar
    with tarfile.open(seg_dir / "b00/host_00000.tar", "r:") as tf:
        clks = sorted((m for m in tf.getmembers() if m.isfile() and m.name.endswith("clock.json")), key=lambda x: x.name)
        if clks:
            return tf.extractfile(clks[0]).read()
    raise FileNotFoundError("clock.json missing")

def _cli(cli_bin: str, args: list[str], timeout: int = 90) -> bytes:
    env = dict(os.environ)
    env["PATH"] = f"{Path(cli_bin).parent}:" + env.get("PATH", "")
    env["ASCEND_VISIBLE_DEVICES"] = ""
    env["CUDA_VISIBLE_DEVICES"] = ""
    r = subprocess.run([cli_bin, *args], env=env, capture_output=True, text=True, timeout=timeout)
    assert r.returncode == 0, f"cli {args[0]} failed rc={r.returncode}: {(r.stderr or '')[-200:]}"
    return r.stdout.encode("utf-8")

def main():
    rcfg = json.loads(sys.argv[1])
    cli_bin = str(Path(rcfg["py_bin"]).parent / "tilexr-straggler")
    s3a = _find_segs(Path(rcfg["case3a_segments_root"]))
    sd2 = next(d for d in s3a if d.name == "00000002")
    s3b1 = _find_segs(Path(rcfg["case3b1_segments_root"]))
    sd_24 = s3b1[0]

    payloads = {
        "F1_healthy_64p_v0214_bucket64/segment.json": (sd2 / "segment.json").read_bytes(),
        "F1_healthy_64p_v0214_bucket64/clock_rank0.json": _extract_clock_rank0(sd2),
        "F1_healthy_64p_v0214_bucket64/b00_host_00000.node_summary.json": (sd2 / "b00/host_00000.node_summary.json").read_bytes(),
        "F1_healthy_64p_v0214_bucket64/b00_host_00000.link_summary.json": (sd2 / "b00/host_00000.link_summary.json").read_bytes(),
        "F1_healthy_64p_v0214_bucket64/summarize_segment_seg2.json": _cli(cli_bin, ["summarize-segment", str(sd2)]),
        "F1_healthy_64p_v0214_bucket64/analyze_link_seg2.json": _cli(cli_bin, ["analyze-link", str(sd2)]),
        "F1_healthy_64p_v0214_bucket64/analyze_link_24p_greedy_split.json": _cli(cli_bin, ["analyze-link", str(sd_24)]),
    }
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", compresslevel=6) as tf:
        for name, data in payloads.items():
            ti = tarfile.TarInfo(name=name)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
    sys.stdout.buffer.write(b"BT14\n")
    sys.stdout.buffer.write(buf.getvalue())
    sys.stdout.buffer.write(b"\nET14\n")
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
    old_root = Path(args["old_v0213_root"])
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

    # 1) 02_: untouched wheel + sanitized audit.json & CMakeCache.txt + SHA256SUMS.txt
    w_src = whl_src_dir / whl_name
    w_raw = w_src.read_bytes()
    w_sha = hashlib.sha256(w_raw).hexdigest()
    assert len(w_raw) == exp_whl_size and w_sha == exp_whl_sha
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

    # 2) 03_: copy 4 already-redacted reports from v0.2.13 archive (leave v0.2.13 untouched)
    copied_03 = []
    for fn in args["reuse_03_files"]:
        src_f = old_root / d03_name / fn
        assert src_f.is_file(), f"missing reused 03 file: {src_f}"
        dst_f = d03 / fn
        shutil.copy2(src_f, dst_f)
        b = dst_f.read_bytes()
        copied_03.append({"name": fn, "size": len(b), "sha256": hashlib.sha256(b).hexdigest()})

    # 3) 04_: copy F1_healthy_32p & Exp1_slow_link_hit_32p from v0.2.13 archive
    copied_04 = {}
    for sub in args["reuse_04_dirs"]:
        src_d = old_root / d04_name / sub
        assert src_d.is_dir(), f"missing reused 04 dir: {src_d}"
        dst_d = d04 / sub
        if dst_d.exists():
            shutil.rmtree(dst_d)
        shutil.copytree(src_d, dst_d)
        copied_04[sub] = sorted(p.name for p in dst_d.iterdir() if p.is_file())

    # 4) 04_/F1_healthy_64p_v0214_bucket64/: pure CPU read-only extract (zero NPU, direct CLI)
    ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
    opts = [
        "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["entry_port"])),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
        "-o", "LogLevel=ERROR",
    ]
    r = subprocess.run(
        [ssh_bin, *opts, f"root@{args['entry_host']}", f"{args['python_bin']} -B - {shlex.quote(json.dumps(args['remote_cfg']))}"],
        input=REMOTE_EX.encode("utf-8"), capture_output=True, timeout=240, creationflags=NO_WIN,
    )
    so = r.stdout
    b_idx = so.find(b"BT14\n")
    e_idx = so.rfind(b"\nET14")
    if r.returncode != 0 or b_idx < 0 or e_idx <= b_idx:
        sys.stdout.write(json.dumps({
            "ok": False, "stage": "remote_extract", "rc": r.returncode,
            "err": _clean(r.stderr.decode("utf-8", "replace"), 320),
            "tail": _clean(so[-220:].decode("utf-8", "replace"), 220),
        }, ensure_ascii=True) + "\n")
        return 0

    tgz_bytes = so[b_idx + 5:e_idx]
    staged_64 = []
    with tarfile.open(fileobj=io.BytesIO(tgz_bytes), mode="r:gz") as tf:
        for m in tf.getmembers():
            if not m.isfile():
                continue
            raw = tf.extractfile(m).read()
            obj = _san_obj(json.loads(raw.decode("utf-8")), rules)
            hits = {}
            _scan_obj(obj, pats, hits)
            out_b = (json.dumps(obj, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
            json.loads(out_b.decode("utf-8"))
            out_p = d04 / m.name
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_bytes(out_b)
            entry = {"rel": m.name, "size": len(out_b), "sha256": hashlib.sha256(out_b).hexdigest(), "hits": hits}
            if m.name.endswith("segment.json"):
                entry["bucket_count"] = obj.get("bucket_count")
                entry["n_bundles"] = len(obj.get("bundles") or [])
            elif m.name.endswith("clock_rank0.json"):
                entry["last_segment"] = obj.get("last_segment")
            elif m.name.endswith("summarize_segment_seg2.json"):
                entry["elapsed_ms"] = round((obj.get("elapsed_ns") or 0) / 1e6, 2)
                entry["link_healthy"] = (obj.get("link_check") or {}).get("healthy")
            elif m.name.endswith("analyze_link_seg2.json"):
                entry["healthy"] = obj.get("healthy")
            elif m.name.endswith("analyze_link_24p_greedy_split.json"):
                entry["healthy"] = obj.get("healthy")
                entry["domains"] = [{"id": d.get("domain_id"), "n": len(d.get("present_ranks") or []), "complete": d.get("complete")} for d in (obj.get("domains") or [])]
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
        "staged_64_v0214": staged_64,
    }, ensure_ascii=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
