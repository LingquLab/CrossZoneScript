#!/usr/bin/env python3
"""Pure-CPU extract and sanitize P0 C_v0212_core3 seg 0 samples into 04_/F1_healthy_64p/ (no analyze_hccl)."""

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

def _run_cli(py_bin, cli_args, timeout=90):
    py_dir = str(Path(py_bin).parent)
    env = dict(os.environ)
    env["PATH"] = f"{py_dir}:" + env.get("PATH", "")
    env["ASCEND_VISIBLE_DEVICES"] = ""
    env["CUDA_VISIBLE_DEVICES"] = ""
    cli_bin = Path(py_dir) / "tilexr-straggler"
    cmd = ([str(cli_bin)] if cli_bin.is_file() else [py_bin, "-B", "-m", "tilexr_straggler.cli"]) + [str(a) for a in cli_args]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
    return p.returncode, (p.stdout or ""), (p.stderr or "")

def _extract_clock_rank0(tar_path: Path) -> bytes:
    with tarfile.open(tar_path, "r:") as tf:
        for m in tf.getmembers():
            if m.isfile() and m.name.endswith("rank0/clock.json"):
                return tf.extractfile(m).read()
    raise FileNotFoundError("rank0/clock.json missing")

def main():
    rcfg = json.loads(sys.argv[1])
    sd0 = Path(rcfg["seg0_dir"])
    py_bin = rcfg["py_bin"]
    rc, out, err = _run_cli(py_bin, ["analyze-link", str(sd0)], timeout=90)
    assert rc == 0, f"analyze-link failed: {err[-200:]}"
    payloads = {
        "F1_healthy_64p/segment.json": (sd0 / "segment.json").read_bytes(),
        "F1_healthy_64p/host_00000.node_summary.json": (sd0 / "host_00000.node_summary.json").read_bytes(),
        "F1_healthy_64p/host_00000.link_summary.json": (sd0 / "host_00000.link_summary.json").read_bytes(),
        "F1_healthy_64p/analyze_link_seg0.json": out.encode("utf-8"),
        "F1_healthy_64p/clock_rank0.json": _extract_clock_rank0(sd0 / "host_00000.tar"),
    }
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", compresslevel=6) as tf:
        for name, data in payloads.items():
            ti = tarfile.TarInfo(name=name)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
    sys.stdout.buffer.write(b"BT64\n")
    sys.stdout.buffer.write(buf.getvalue())
    sys.stdout.buffer.write(b"\nET64\n")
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


def _clean(t: object, lim: int = 260) -> str:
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
        "-o", "LogLevel=ERROR",
    ]
    r = subprocess.run(
        [ssh_bin, *opts, f"root@{args['entry_host']}", f"{args['python_bin']} -B - {shlex.quote(json.dumps(args['remote_cfg']))}"],
        input=REMOTE_EX.encode("utf-8"), capture_output=True, timeout=180, creationflags=NO_WIN,
    )
    so = r.stdout
    bi = so.find(b"BT64\n")
    ei = so.rfind(b"\nET64\n")
    if r.returncode != 0 or bi < 0 or ei <= bi:
        sys.stdout.write(json.dumps({"ok": False, "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"))}) + "\n")
        return 0
    tgz = so[bi + 5:ei]
    d04 = Path(args["dst_root"]) / args["dir04_name"]
    rules = args["rep_rules"]
    pats = args["scan_patterns"]
    staged = []
    with tarfile.open(fileobj=io.BytesIO(tgz), mode="r:gz") as tf:
        for m in tf.getmembers():
            if not m.isfile():
                continue
            obj = _san_obj(json.loads(tf.extractfile(m).read().decode("utf-8")), rules)
            sh = {}
            _scan_obj(obj, pats, sh)
            assert not sh, f"hits in {m.name}: {sh}"
            data = (json.dumps(obj, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
            dst = d04 / m.name
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
            staged.append({"rel": m.name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "hits": sh})
    sys.stdout.write(json.dumps({"ok": True, "staged_64p": staged}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
