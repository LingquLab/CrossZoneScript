#!/usr/bin/env python3
"""Read-only zero-NPU validator for the 3 already-captured PR #297 64P Zero-Copy profiling captures."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys

SCRIPT_DIR = str(Path(__file__).resolve().parent)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import modelarts_workers  # noqa: E402

EXTRA_KEY_DIR = Path(r"D:\work\盘古训练关键问题\pem")
WIN_USER = "l00826879"
JOB_NAME = "ma-job-a9d147ce-9c23-4b7c-b9de-6c8f9058cc22"
RUN_DIR = f"/mnt/sfsturbo/tilexr/workspaces/{WIN_USER}/runs/20261229_155616_{JOB_NAME}"
VERIFY_ROOT = f"/mnt/sfsturbo/tilexr/workspaces/{WIN_USER}/repos/verify-20261229"

JOB_TEXT = """作业ID
a9d147ce-9c23-4b7c-b9de-6c8f9058cc22
SSH 远程开发
密钥对public_huabei3_fp8
ssh://root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com:31634
工作目录
/home/ma-user/modelarts/user-job-dir
实例数
16
"""

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

VERIFY_PY = r"""import json, os, re, subprocess, sys
from pathlib import Path

run_dir = CFG["run_dir"]
verify_root = CFG["verify_root"]
prof_py = os.path.join(verify_root, "profiling-py")
mapping_path = Path(verify_root) / "pr297-on" / "install" / "share" / "tilexr" / "profiling" / "tilexr_alltoall_a5.mapping.json"
prof_dir = Path(run_dir) / "nodes" / "worker-0" / "results" / "prof_pr297_3b"

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

def clean_s(val, limit=240):
    s = str(val or "").replace("\r\n", "\n").replace("\r", "\n")
    return CTRL_RE.sub(" ", s)[:limit]

sys.path.insert(0, prof_py)
import tilexr_profiling.manifest as tx_manifest
import tilexr_profiling.pairing as tx_pairing

expected_fp = tx_manifest.mapping_fingerprint(mapping_path)
subprocess.run(["ls", "-la", str(prof_dir)], capture_output=True, timeout=10)

capture_dirs = []
if prof_dir.is_dir():
    for entry in sorted(prof_dir.iterdir()):
        if not entry.is_dir():
            continue
        subprocess.run(["ls", "-la", str(entry)], capture_output=True, timeout=10)
        if any(".manifest-" in p.name and p.name.endswith(".json") for p in entry.iterdir()):
            capture_dirs.append(entry)

captures = []
all_ok = len(capture_dirs) == 3

for cdir in capture_dirs:
    files = sorted(p.name for p in cdir.iterdir() if p.is_file())
    recs = [str(cdir / fn) for fn in files if fn.endswith(".records.bin")]
    shard_by_base = {}
    for fn in files:
        m = re.match(r"^(.+)\.manifest-(\d+)\.json$", fn)
        if m:
            base, rev = m.group(1), int(m.group(2))
            prev = shard_by_base.get(base)
            if prev is None or rev > prev[0]:
                shard_by_base[base] = (rev, cdir / fn)
    shards = [v[1] for _, v in sorted(shard_by_base.items())]

    info = {
        "dir": clean_s(cdir.name, 80),
        "records": len(recs),
        "shards": len(shards),
    }

    run_ok = False
    run_capture_id = ""
    try:
        run = tx_pairing.load_profile_run(mapping_path, [Path(r) for r in recs], manifest=None)
        run_capture_id = str(getattr(run, "capture_id", "") or "")
        info["capture_id"] = clean_s(run_capture_id, 80)
        info["status"] = clean_s(getattr(run, "status", ""), 40)
        info["expected_stream_count"] = getattr(run, "expected_stream_count", None)
        info["present_stream_count"] = getattr(run, "present_stream_count", None)
        info["usable_stream_count"] = getattr(run, "usable_stream_count", None)
        info["missing_stream_count"] = getattr(run, "missing_stream_count", None)
        info["dropped_stream_count"] = getattr(run, "dropped_stream_count", None)
        info["overflowed_stream_count"] = getattr(run, "overflowed_stream_count", None)
        diags = getattr(run, "diagnostics", ()) or ()
        info["diagnostics_count"] = len(diags)
        info["launches_count"] = len(getattr(run, "launches", ()) or ())
        run_ok = (
            info["status"] == "complete"
            and info["present_stream_count"] == 3072
            and info["usable_stream_count"] == 3072
            and info["missing_stream_count"] == 0
            and info["dropped_stream_count"] == 0
            and info["overflowed_stream_count"] == 0
            and info["diagnostics_count"] == 0
        )
    except Exception as exc:
        info["run_error"] = clean_s(type(exc).__name__ + ": " + str(exc), 200)

    seen_ranks = set()
    total_participants = 0
    first_inv_vals = set()
    shard_errors = []
    validated_shards = 0

    for sp in shards:
        try:
            with open(sp, "r", encoding="utf-8") as sf:
                raw_shard = json.load(sf)
            if raw_shard.get("schema") != tx_manifest.SHARD_SCHEMA:
                raise ValueError("bad_schema")
            rank = raw_shard.get("rank")
            if isinstance(rank, bool) or not isinstance(rank, int) or rank < 0 or rank >= 64:
                raise ValueError("bad_rank")
            if rank in seen_ranks:
                raise ValueError("dup_rank_" + str(rank))
            seen_ranks.add(rank)
            shard_copy = dict(raw_shard)
            shard_copy.pop("rank", None)
            shard_copy["schema"] = tx_manifest.MANIFEST_SCHEMA
            validated = tx_manifest.load_manifest(shard_copy, mapping_path)
            if validated["capture_id"] != run_capture_id:
                raise ValueError("capture_id_mismatch")
            if validated["mapping_sha256"] != expected_fp:
                raise ValueError("mapping_fp_mismatch")
            attrs = validated.get("attributes") or {}
            vers = validated.get("versions") or {}
            if attrs.get("expected_logical_lane_count") != "48":
                raise ValueError("bad_lanes_attr")
            if attrs.get("expected_rank_count") != "64":
                raise ValueError("bad_rank_count_attr")
            if "zero_copy=1" not in str(attrs.get("shape") or ""):
                raise ValueError("missing_zero_copy_shape")
            if vers.get("kernel_version") != "grouped_alltoall_a5_markers.v1":
                raise ValueError("bad_kernel_version")
            parts = validated.get("participants") or []
            if len(parts) != 48 or any(p.get("rank") != rank for p in parts):
                raise ValueError("bad_participants")
            total_participants += len(parts)
            first_inv_vals.add(str(attrs.get("first_invocation")))
            validated_shards += 1
        except Exception as exc:
            if len(shard_errors) < 5:
                shard_errors.append(clean_s(sp.name + ": " + type(exc).__name__ + ": " + str(exc), 160))

    info["validated_shards"] = validated_shards
    info["unique_ranks"] = len(seen_ranks)
    info["total_participants"] = total_participants
    info["first_invocation"] = sorted(first_inv_vals)
    info["shard_errors"] = shard_errors

    cap_ok = (
        len(recs) == 64
        and len(shards) == 64
        and run_ok
        and len(shard_errors) == 0
        and len(seen_ranks) == 64
        and total_participants == 3072
    )
    info["ok"] = cap_ok
    if not cap_ok:
        all_ok = False
    captures.append(info)

out = {
    "ok": all_ok,
    "capture_count": len(captures),
    "captures": captures,
}
print("__MA_JSON__" + json.dumps(out, ensure_ascii=False, separators=(",", ":")))
"""


def _clean(value: object, limit: int = 300, key_file: Path | None = None) -> str:
    text = str(value or "")
    scrubs: list[str] = [str(EXTRA_KEY_DIR), str(EXTRA_KEY_DIR).replace("\\", "/")]
    if key_file is not None:
        scrubs.extend([str(key_file), str(key_file).replace("\\", "/"), key_file.name])
    for needle in scrubs:
        if needle:
            text = text.replace(needle, "<key>")
    text = CTRL_RE.sub(" ", text).replace("\r\n", "\n").replace("\r", "\n")
    return text.strip()[:limit]


def _find_key(key_name: str) -> Path | None:
    search_dirs: list[Path] = [EXTRA_KEY_DIR, Path.home() / ".ssh"]
    up = os.environ.get("USERPROFILE")
    if up:
        alt = Path(up) / ".ssh"
        if alt not in search_dirs:
            search_dirs.append(alt)
    found = modelarts_workers.find_private_key(key_name, search_dirs)
    if found is not None:
        return found
    if not EXTRA_KEY_DIR.is_dir():
        return None
    files = [p for p in sorted(EXTRA_KEY_DIR.iterdir()) if p.is_file() and not p.name.lower().endswith(".pub")]
    pems = [p for p in files if p.name.lower().endswith(".pem")]
    for p in files:
        ln = p.name.lower()
        if "huabei3" in ln and "fp8" in ln:
            return p
    for p in files:
        if "huabei3" in p.name.lower():
            return p
    if len(pems) == 1:
        return pems[0]
    return None


def _emit_err(payload: dict) -> int:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if len(raw.encode("utf-8")) > 2400:
        raw = raw.encode("utf-8")[:2400].decode("utf-8", errors="ignore")
    sys.stderr.write(raw + "\n")
    sys.stderr.flush()
    return 1


def main() -> int:
    parsed = modelarts_workers.parse_job_text(JOB_TEXT)
    key_file = _find_key(parsed.get("key_pair") or "")
    if key_file is None:
        return _emit_err({"ok": False, "stage": "find_key", "error": "private_key_not_found"})

    cfg = {"run_dir": RUN_DIR, "verify_root": VERIFY_ROOT}
    script = f"import json\nCFG = json.loads({json.dumps(json.dumps(cfg))})\n" + VERIFY_PY
    try:
        res = modelarts_workers.run_entry_python(parsed["entry"], key_file, script, timeout=60)
    except Exception as exc:
        return _emit_err({"ok": False, "stage": "verify_prof_offline", "error": f"{type(exc).__name__}: {_clean(exc, 400, key_file)}"})

    if not res.get("ok"):
        return _emit_err(res)
    sys.stdout.write(json.dumps(res, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
