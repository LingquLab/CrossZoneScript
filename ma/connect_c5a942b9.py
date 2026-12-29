#!/usr/bin/env python3
"""Read-only 8-worker ModelArts SSH discovery, topology, occupancy, and verify-dir probe for c5a942b9."""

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
VERIFY_DIR = "/mnt/sfsturbo/tilexr/workspaces/l00826879/repos/verify-20261229"

JOB_TEXT = """作业ID
c5a942b9-51d9-4017-8118-46559b32e007
SSH 远程开发
密钥对public_huabei3_fp8
ssh://root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com:31116
工作目录
/home/ma-user/modelarts/user-job-dir
实例数
8
计算节点信息
worker-0: 12.16.30.254
worker-1: 12.16.12.94
worker-2: 12.16.50.86
worker-3: 12.16.35.252
worker-4: 12.16.29.193
worker-5: 12.16.19.194
worker-6: 12.16.21.62
worker-7: 12.16.21.155
"""

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

WORKER_SNIP_PY = r"""import json, os, re, subprocess

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
FLAG_SECRET_RE = re.compile(
    r"(--(?:token|password|passwd|secret|api[-_]?key|access[-_]?key|secret[-_]?key|ak|sk)(?:=|\s+))(\S+)",
    re.IGNORECASE,
)
KV_SECRET_RE = re.compile(
    r"(\b(?:token|password|passwd|secret|api[-_]?key|access[-_]?key|secret[-_]?key|ak|sk)=)(\S+)",
    re.IGNORECASE,
)
URL_CRED_RE = re.compile(r"(://)([^/\s:@]+):([^/\s@]+)(@)")
KW_RE = re.compile(
    r"(train|pretrain|finetune|torchrun|msrun|deepspeed|mindspeed|megatron|full5|clock|a5_clock|msopprof|calib|a5_zerocopy|ray|mpirun|pdsh|bisheng|tar)",
    re.IGNORECASE,
)
EXCLUDE_RE = re.compile(r"\b(sleep|sshd|jupyter|jupyterlab|ma-training-toolkit)\b", re.IGNORECASE)
NUM_RE = re.compile(r"\b\d+\b")

def clean(text, limit=90):
    s = str(text or "")
    s = URL_CRED_RE.sub(r"\1***:***\4", s)
    s = FLAG_SECRET_RE.sub(r"\1<redacted>", s)
    s = KV_SECRET_RE.sub(r"\1<redacted>", s)
    s = CTRL_RE.sub(" ", s).replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    return re.sub(r"\s+", " ", s).strip()[:limit]

spod = {}
try:
    sp = subprocess.run(["npu-smi", "info", "-t", "spod-info", "-i", "0"], capture_output=True, text=True, timeout=10)
    if sp.returncode == 0:
        for ln in sp.stdout.splitlines():
            for key in ("Super Pod Size", "Super Pod ID", "Chassis ID", "Server Index"):
                if key in ln and ":" in ln:
                    spod[key] = clean(ln.split(":", 1)[1], 32)
except Exception:
    pass

npu_rows = []
try:
    npu = subprocess.run(["npu-smi", "info"], capture_output=True, text=True, timeout=15)
    if npu.returncode == 0:
        in_proc = False
        for raw in npu.stdout.splitlines():
            line = raw.strip()
            if "Process id" in line:
                in_proc = True
                continue
            if in_proc and line.startswith("|") and not line.startswith("|=") and not line.startswith("+"):
                body = line.strip("|")
                if "No running processes" in body:
                    continue
                toks = body.replace("|", " ").split()
                if len(toks) >= 3 and toks[0].isdigit() and toks[1].isdigit():
                    npu_rows.append(int(toks[1]))
except Exception:
    pass

pmap = {}
try:
    ps = subprocess.run(["ps", "-eo", "pid=,ppid=,comm=,args="], capture_output=True, text=True, timeout=10)
    if ps.returncode == 0:
        for raw in ps.stdout.splitlines():
            parts = raw.strip().split(None, 3)
            if len(parts) >= 3 and parts[0].isdigit():
                pmap[int(parts[0])] = (
                    clean(parts[2], 32),
                    clean(parts[3] if len(parts) > 3 else parts[2], 140),
                )
except Exception:
    pass

groups = {}
for pid in sorted(set(npu_rows)):
    comm, cmd = pmap.get(pid, ("", ""))
    key = (comm, NUM_RE.sub("<N>", cmd)[:90])
    ent = groups.get(key)
    if ent is None:
        groups[key] = {"cnt": 1, "comm": comm, "cmd": cmd[:90]}
    else:
        ent["cnt"] += 1

lnch = []
seen_l = set()
me = os.getpid()
pid_set = set(npu_rows)
for pid in sorted(pmap):
    if pid <= 1 or pid == me or pid in pid_set:
        continue
    comm, cmd = pmap[pid]
    if cmd.startswith("python3 -"):
        continue
    if EXCLUDE_RE.search(comm) or EXCLUDE_RE.search(cmd):
        continue
    if KW_RE.search(comm) or KW_RE.search(cmd):
        lk = (comm, NUM_RE.sub("<N>", cmd)[:90])
        if lk in seen_l:
            continue
        seen_l.add(lk)
        lnch.append({"comm": comm, "cmd": cmd[:90]})
        if len(lnch) >= 3:
            break

print(json.dumps({
    "ok": True,
    "spod": spod,
    "occ": len(npu_rows),
    "npu": sorted(groups.values(), key=lambda x: (-x["cnt"], x["comm"]))[:4],
    "lnch": lnch,
}, ensure_ascii=False))
"""

EXTRA_PROBE_PY = r"""import concurrent.futures, json, os, subprocess

workers = CFG["workers"]
verify_dir = CFG["verify_dir"]
snip = CFG["worker_snip_py"]

verify_info = {"exists": os.path.isdir(verify_dir), "entries": []}
if verify_info["exists"]:
    try:
        verify_info["entries"] = sorted(os.listdir(verify_dir))[:32]
    except Exception as exc:
        verify_info["error"] = type(exc).__name__

def probe_one(w):
    name = w["name"]
    if name == "worker-0":
        cmd = ["python3", "-"]
    else:
        cmd = [
            "ssh", "-p", str(w["ssh_port"]),
            "-o", "BatchMode=yes",
            "-o", "ConnectTimeout=6",
            "-o", "StrictHostKeyChecking=no",
            "-o", "UserKnownHostsFile=/dev/null",
            "root@" + str(w["ssh_target"]),
            "python3 -",
        ]
    try:
        p = subprocess.run(cmd, input=snip, capture_output=True, text=True, timeout=20)
    except Exception as exc:
        return name, {"ok": False, "error": type(exc).__name__}
    if p.returncode != 0:
        return name, {"ok": False, "error": "rc_" + str(p.returncode)}
    lines = [ln.strip() for ln in (p.stdout or "").splitlines() if ln.strip()]
    if not lines:
        return name, {"ok": False, "error": "empty_stdout"}
    try:
        return name, json.loads(lines[-1])
    except Exception as exc:
        return name, {"ok": False, "error": "json_" + type(exc).__name__}

with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
    topo = dict(ex.map(probe_one, workers))

print("__MA_JSON__" + json.dumps({
    "ok": True,
    "verify_dir": verify_info,
    "topology_and_occupancy": topo,
}, ensure_ascii=False, separators=(",", ":")))
"""


def _clean_text(value: object, limit: int = 160, key_file: Path | None = None) -> str:
    text = str(value or "")
    scrub_targets: list[str] = [str(EXTRA_KEY_DIR), str(EXTRA_KEY_DIR).replace("\\", "/")]
    if key_file is not None:
        scrub_targets.extend([str(key_file), str(key_file).replace("\\", "/"), key_file.name])
    for needle in scrub_targets:
        if needle:
            text = text.replace(needle, "<key>")
    text = CTRL_RE.sub(" ", text).replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    return " ".join(text.split())[:limit]


def _compact_failure(payload: dict) -> str:
    workers = payload.get("workers")
    if isinstance(workers, list):
        ok_workers = [w for w in workers if w.get("ok")]
        failed = [
            {
                "name": w.get("name"),
                "ip": w.get("ip"),
                "ssh_target": w.get("ssh_target"),
                "ssh_port": w.get("ssh_port"),
                "discovery": w.get("discovery"),
                "error": w.get("error", ""),
            }
            for w in workers if not w.get("ok")
        ]
        summary: dict = {
            "ok": False,
            "job_id": payload.get("job_id"),
            "green_user": payload.get("green_user"),
            "key_found": payload.get("key_found"),
            "ssh_bin_found": payload.get("ssh_bin_found"),
            "worker_count": payload.get("worker_count"),
            "ok_count": len(ok_workers),
            "shared_nfs_mounts": payload.get("shared_nfs_mounts") or [],
            "failed_workers": failed[:8],
        }
    else:
        summary = dict(payload)
    encoded = json.dumps(summary, ensure_ascii=False, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > 2400:
        encoded = encoded.encode("utf-8")[:2400].decode("utf-8", errors="ignore")
    return encoded


def _emit(payload: dict, rc: int) -> int:
    if rc == 0:
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        if len(raw.encode("utf-8")) > 12000:
            topo = payload.get("topology_and_occupancy")
            if isinstance(topo, dict):
                for v in topo.values():
                    if isinstance(v, dict):
                        v.pop("lnch", None)
            raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        sys.stdout.write(raw + "\n")
        sys.stdout.flush()
    else:
        sys.stderr.write(_compact_failure(payload) + "\n")
        sys.stderr.flush()
    return rc


def _find_key_in_extra_dir(extra_dir: Path) -> tuple[Path | None, bool, int]:
    if not extra_dir.is_dir():
        return None, False, 0
    files = [
        item for item in sorted(extra_dir.iterdir())
        if item.is_file() and not item.name.lower().endswith(".pub")
    ]
    pem_files = [item for item in files if item.name.lower().endswith(".pem")]
    for item in files:
        lname = item.name.lower()
        if "huabei3" in lname and "fp8" in lname:
            return item, True, len(pem_files)
    for item in files:
        if "huabei3" in item.name.lower():
            return item, True, len(pem_files)
    if len(pem_files) == 1:
        return pem_files[0], True, 1
    return None, True, len(pem_files)


def main() -> int:
    parsed = modelarts_workers.parse_job_text(JOB_TEXT)
    try:
        green_user = modelarts_workers.resolve_workspace_user()
    except Exception:
        green_user = "unknown"

    ssh_bin_found = bool(modelarts_workers.find_openssh_tool("ssh"))
    search_dirs: list[Path] = [EXTRA_KEY_DIR, Path.home() / ".ssh"]
    user_profile = os.environ.get("USERPROFILE")
    if user_profile:
        alt = Path(user_profile) / ".ssh"
        if alt not in search_dirs:
            search_dirs.append(alt)

    key_name = parsed.get("key_pair") or ""
    key_file = modelarts_workers.find_private_key(key_name, search_dirs) if key_name else None
    extra_dir_exists = EXTRA_KEY_DIR.is_dir()
    pem_count = 0
    if key_file is None:
        key_file, extra_dir_exists, pem_count = _find_key_in_extra_dir(EXTRA_KEY_DIR)
    if key_file is None:
        return _emit(
            {
                "ok": False,
                "error": "private_key_not_found",
                "key_pair": key_name,
                "green_user": green_user,
                "key_found": False,
                "ssh_bin_found": ssh_bin_found,
                "extra_dir_exists": extra_dir_exists,
                "pem_count": pem_count,
            },
            1,
        )

    try:
        res = modelarts_workers.run_remote(
            parsed=parsed,
            key_file=key_file,
            port_range=(30000, 30200),
            fallback_end=31000,
            exec_cmd=None,
            selected_workers=None,
            timeout=120,
        )
    except Exception as exc:
        return _emit(
            {
                "ok": False,
                "job_id": parsed.get("job_id"),
                "green_user": green_user,
                "key_found": True,
                "ssh_bin_found": ssh_bin_found,
                "error": f"{type(exc).__name__}: {_clean_text(exc, 300, key_file)}",
            },
            1,
        )

    workers_out = []
    for w in res.get("workers") or []:
        entry: dict = {
            "name": w.get("name"),
            "ip": w.get("ip"),
            "ssh_target": w.get("ssh_target"),
            "ssh_port": w.get("ssh_port"),
            "discovery": w.get("discovery"),
            "ok": bool(w.get("ok")),
            "hostname": w.get("hostname"),
            "npu_count": w.get("npu_count"),
        }
        err = _clean_text(w.get("error"), 160, key_file)
        if err:
            entry["error"] = err
        workers_out.append(entry)

    ok = bool(res.get("all_ok"))
    payload: dict = {
        "ok": ok,
        "job_id": res.get("job_id"),
        "ma_job_name": res.get("ma_job_name"),
        "ma_job_start_time": res.get("ma_job_start_time"),
        "green_user": green_user,
        "key_found": True,
        "ssh_bin_found": ssh_bin_found,
        "worker_count": res.get("worker_count"),
        "queried_count": res.get("queried_count"),
        "elapsed_s": res.get("elapsed_s"),
        "shared_nfs_mounts": res.get("shared_nfs_mounts") or [],
        "workers": workers_out,
    }

    if ok:
        cfg = {
            "workers": [
                {"name": w["name"], "ssh_target": w["ssh_target"], "ssh_port": w["ssh_port"]}
                for w in workers_out
            ],
            "verify_dir": VERIFY_DIR,
            "worker_snip_py": WORKER_SNIP_PY,
        }
        script = f"import json\nCFG = json.loads({json.dumps(json.dumps(cfg))})\n" + EXTRA_PROBE_PY
        try:
            extra = modelarts_workers.run_entry_python(parsed["entry"], key_file, script, timeout=45)
            payload["verify_dir"] = extra.get("verify_dir")
            payload["topology_and_occupancy"] = extra.get("topology_and_occupancy")
        except Exception as exc:
            payload["extra_error"] = f"{type(exc).__name__}: {_clean_text(exc, 240, key_file)}"

    return _emit(payload, 0 if ok else 1)


if __name__ == "__main__":
    raise SystemExit(main())
