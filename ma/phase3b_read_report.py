#!/usr/bin/env python3
"""Read-only: fetch full Phase 3B report, Phase 3A CLOCK_RES lines, Case 5/6 logs, and prof_pr297_3b summary."""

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

READ_PY = r"""import json, os, re, subprocess

run_dir = CFG["run_dir"]
results_dir = os.path.join(run_dir, "nodes", "worker-0", "results")
report_path = os.path.join(results_dir, "pr290_294_297_phase3b.json")
p3a_logs = os.path.join(results_dir, "p3a_logs")
p3b_logs = os.path.join(results_dir, "p3b_logs")
prof_dir = os.path.join(results_dir, "prof_pr297_3b")

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

def clean_s(val, limit=400):
    s = str(val or "").replace("\r\n", "\n").replace("\r", "\n")
    s = CTRL_RE.sub(" ", s)
    return s[:limit]

def clean_obj(obj):
    if isinstance(obj, str):
        return clean_s(obj, 600)
    if isinstance(obj, list):
        return [clean_obj(x) for x in obj]
    if isinstance(obj, dict):
        return {clean_s(k, 120): clean_obj(v) for k, v in obj.items()}
    return obj

for d in (results_dir, p3a_logs, p3b_logs, prof_dir):
    subprocess.run(["ls", "-la", d], capture_output=True, timeout=10)

report = None
if os.path.isfile(report_path):
    with open(report_path, "r", encoding="utf-8", errors="replace") as rf:
        report = clean_obj(json.load(rf))

def read_clock_and_tail(log_path, want_tail=False):
    if not os.path.isfile(log_path):
        return {"exists": False}
    with open(log_path, "r", encoding="utf-8", errors="replace") as lf:
        lines = [clean_s(ln.strip(), 320) for ln in lf.read().splitlines()]
    clock = [ln for ln in lines if "CLOCK_RES" in ln]
    out = {"exists": True, "clock_res": clock[-8:]}
    if want_tail:
        out["tail"] = lines[-12:]
    return out

p3a_clock = {
    name: read_clock_and_tail(os.path.join(p3a_logs, name + "_rank0.log"), want_tail=False)
    for name in ("pr290_16p_il0_1g", "pr290_32p_il0_1g")
}

inspect_names = {"pr297_64p_zc_dd_1g", "pr297_64p_zc_bal64_prof"}
if isinstance(report, dict):
    for c in report.get("cases") or []:
        if not c.get("ok"):
            inspect_names.add(str(c.get("name") or ""))

p3b_case_logs = {
    name: read_clock_and_tail(os.path.join(p3b_logs, name + "_rank0.log"), want_tail=True)
    for name in sorted(inspect_names) if name
}

prof_summary = {"exists": os.path.isdir(prof_dir), "subdirs": []}
if os.path.isdir(prof_dir):
    entries = sorted(os.listdir(prof_dir))
    prof_summary["top_count"] = len(entries)
    for ent in entries[:8]:
        sub = os.path.join(prof_dir, ent)
        if not os.path.isdir(sub):
            continue
        subprocess.run(["ls", "-la", sub], capture_output=True, timeout=10)
        files = sorted(os.listdir(sub))
        recs = [f for f in files if f.endswith(".records.bin")]
        manifests = [f for f in files if ".manifest-" in f and f.endswith(".json")]
        events = [f for f in files if ".events-" in f and f.endswith(".json")]
        completions = [f for f in files if f.endswith(".completion.json")]
        info = {
            "dir": clean_s(ent, 80),
            "total_files": len(files),
            "records_bin": len(recs),
            "manifest_json": len(manifests),
            "events_json": len(events),
            "completion_json": len(completions),
        }
        if manifests:
            try:
                with open(os.path.join(sub, manifests[0]), "r", encoding="utf-8", errors="replace") as sf:
                    s0 = json.load(sf)
                info["sample_shard"] = clean_s(manifests[0], 100)
                info["top_keys"] = sorted(str(k) for k in s0.keys())[:20]
                info["attributes"] = clean_obj(s0.get("attributes"))
                info["versions"] = clean_obj(s0.get("versions"))
                info["participant_count"] = len(s0.get("participants") or [])
            except Exception as exc:
                info["shard_err"] = clean_s(type(exc).__name__ + ": " + str(exc), 160)
        prof_summary["subdirs"].append(info)

out = {
    "ok": True,
    "report_exists": report is not None,
    "report": report,
    "p3a_clock": p3a_clock,
    "p3b_case_logs": p3b_case_logs,
    "prof_pr297_3b": prof_summary,
}

raw = json.dumps(out, ensure_ascii=False, separators=(",", ":"))
if len(raw.encode("utf-8")) > 19500:
    for d in out["p3b_case_logs"].values():
        if "tail" in d:
            d["tail"] = [clean_s(x, 180) for x in d["tail"][-6:]]
    raw = json.dumps(out, ensure_ascii=False, separators=(",", ":"))
if len(raw.encode("utf-8")) > 19500:
    out["prof_pr297_3b"]["subdirs"] = out["prof_pr297_3b"]["subdirs"][:4]
    raw = json.dumps(out, ensure_ascii=False, separators=(",", ":"))
print("__MA_JSON__" + raw)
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

    cfg = {"run_dir": RUN_DIR}
    script = f"import json\nCFG = json.loads({json.dumps(json.dumps(cfg))})\n" + READ_PY
    try:
        res = modelarts_workers.run_entry_python(parsed["entry"], key_file, script, timeout=45)
    except Exception as exc:
        return _emit_err({"ok": False, "stage": "read_report", "error": f"{type(exc).__name__}: {_clean(exc, 400, key_file)}"})

    if not res.get("ok"):
        return _emit_err(res)
    sys.stdout.write(json.dumps(res, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
