#!/usr/bin/env python3
"""Safely abort any stuck read-only OBS scan process and collect non-recursive L1/L2 OBS prefixes (zero writes, zero creds, zero NPU)."""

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

REMOTE_CHECK = r'''#!/usr/bin/env python3
import datetime, json, os, signal, sys, time
os.environ["ASCEND_VISIBLE_DEVICES"] = ""
os.environ["CUDA_VISIBLE_DEVICES"] = ""

BUCKET_URI = sys.argv[1].rstrip("/") + "/"
NEEDLE = BUCKET_URI.rstrip("/")

def _ancestors():
    anc = {os.getpid()}
    cur = os.getpid()
    for _ in range(32):
        try:
            st = open(f"/proc/{cur}/stat", "r", encoding="utf-8", errors="replace").read()
            ppid = int(st.rsplit(")", 1)[1].split()[1])
        except Exception:
            break
        if ppid <= 1 or ppid in anc:
            break
        anc.add(ppid)
        cur = ppid
    return anc

def _find_my_scans():
    anc = _ancestors()
    my_uid = os.getuid()
    found = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        pid = int(entry)
        if pid in anc:
            continue
        try:
            st = os.stat(f"/proc/{pid}")
            if st.st_uid != my_uid:
                continue
            raw = open(f"/proc/{pid}/cmdline", "rb").read()
        except Exception:
            continue
        cmd = raw.replace(b"\x00", b" ").decode("utf-8", "replace").strip()
        if NEEDLE in cmd and "python" in cmd.lower():
            found.append((pid, cmd[:220]))
    return found

def _kill_scans(found):
    killed = []
    for pid, cmd in found:
        rec = {"pid": pid, "cmd": cmd, "term_sent": False, "kill_sent": False, "alive_after": False}
        try:
            os.kill(pid, signal.SIGTERM)
            rec["term_sent"] = True
        except ProcessLookupError:
            rec["alive_after"] = False
            killed.append(rec)
            continue
        except Exception as exc:
            rec["err"] = type(exc).__name__
        killed.append(rec)
    if killed:
        time.sleep(1.0)
        for rec in killed:
            pid = rec["pid"]
            try:
                os.kill(pid, 0)
                os.kill(pid, signal.SIGKILL)
                rec["kill_sent"] = True
                time.sleep(0.2)
                try:
                    os.kill(pid, 0)
                    rec["alive_after"] = True
                except ProcessLookupError:
                    rec["alive_after"] = False
            except ProcessLookupError:
                rec["alive_after"] = False
            except Exception as exc:
                rec["err2"] = type(exc).__name__
    return killed

out = {
    "uri": BUCKET_URI,
    "host": os.uname().nodename,
    "uid": os.getuid(),
    "found_scans": [],
    "killed_scans": [],
    "l1_complete": False,
    "l1_count": 0,
    "l1_items": [],
    "l2_by_l1": {},
    "notes": [],
}

scans = _find_my_scans()
out["found_scans"] = [{"pid": p, "cmd": c} for p, c in scans]
if scans:
    out["killed_scans"] = _kill_scans(scans)
out["remaining_scans"] = [{"pid": p, "cmd": c} for p, c in _find_my_scans()]

def _alarm(signum, frame):
    raise TimeoutError("deadline_exceeded")

signal.signal(signal.SIGALRM, _alarm)
signal.alarm(45)
t0 = time.monotonic()

try:
    import moxing as mox
    l1_raw = sorted(mox.file.list_directory(BUCKET_URI, recursive=False))
    out["l1_complete"] = len(l1_raw) < 1000
    out["l1_count"] = len(l1_raw)
    if len(l1_raw) >= 1000:
        out["notes"].append("l1_hit_1000_cap")

    # Classify L1 entries and fetch direct L2 names (non-recursive delimiter="/")
    for name in l1_raw[:120]:
        if time.monotonic() - t0 > 38.0:
            out["notes"].append("time_budget_hit")
            break
        clean = name.rstrip("/")
        child_uri = BUCKET_URI + clean
        is_dir = False
        if name.endswith("/"):
            is_dir = True
        else:
            try:
                is_dir = bool(mox.file.is_directory(child_uri))
            except Exception as exc:
                out["notes"].append(f"isdir:{clean}:{type(exc).__name__}")
        rec = {"name": clean + ("/" if is_dir else ""), "is_dir": is_dir}
        if not is_dir:
            try:
                st = mox.file.stat(child_uri)
                rec["bytes"] = int(getattr(st, "length", 0) or 0)
                mt_ts = getattr(st, "mtime_nsec", None)
                rec["mtime"] = datetime.datetime.fromtimestamp(mt_ts / 1e9).strftime("%Y-%m-%d %H:%M:%S") if mt_ts else ""
            except Exception as exc:
                rec["stat_err"] = type(exc).__name__
            out["l1_items"].append(rec)
            continue

        dir_uri = child_uri + "/"
        try:
            l2_raw = sorted(mox.file.list_directory(dir_uri, recursive=False))
            rec["l2_count"] = len(l2_raw)
            rec["l2_maybe_capped"] = len(l2_raw) >= 1000
            out["l2_by_l1"][clean + "/"] = {
                "count": len(l2_raw),
                "maybe_capped": len(l2_raw) >= 1000,
                "items": l2_raw[:120],
                "truncated_view": len(l2_raw) > 120,
            }
        except Exception as exc:
            rec["l2_err"] = f"{type(exc).__name__}:{str(exc)[:100]}"
            out["notes"].append(f"l2:{clean}:{type(exc).__name__}")
        out["l1_items"].append(rec)
except TimeoutError:
    out["notes"].append("sigalrm_45s")
except Exception as exc:
    out["notes"].append(f"err:{type(exc).__name__}:{str(exc)[:160]}")
finally:
    signal.alarm(0)

out["elapsed_s"] = round(time.monotonic() - t0, 2)
out["notes"] = out["notes"][:20]

# Trim l2 views if close to Cross-Zone 30KB limit
while len(json.dumps(out)) > 24000:
    trimmed = False
    for k in list(out["l2_by_l1"].keys()):
        items = out["l2_by_l1"][k]["items"]
        if len(items) > 10:
            out["l2_by_l1"][k]["items"] = items[: len(items) // 2]
            out["l2_by_l1"][k]["truncated_view"] = True
            trimmed = True
    if not trimmed:
        break

print("BABORT")
print(json.dumps(out))
print("EABORT")
'''


def _clean(t: object, lim: int = 260) -> str:
    s = CTRL_RE.sub("?", str(t).replace("\r\n", "\n").replace("\r", "\n"))
    return s if len(s) <= lim else s[:lim] + "...[trunc]"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--args-file", required=True)
    args = json.loads(Path(ap.parse_args().args_file).read_text(encoding="utf-8"))
    ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
    opts = [
        "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["peer_port"])),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
        "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=4",
        "-o", "LogLevel=ERROR",
    ]
    r = subprocess.run(
        [ssh_bin, *opts, f"{args['peer_user']}@{args['entry_host']}", f"{args['python_bin']} -B - {shlex.quote(args['obs_uri'])}"],
        input=REMOTE_CHECK.encode("utf-8"), capture_output=True, timeout=90, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BABORT\n" in so and "\nEABORT" in so:
        sys.stdout.write(so.split("BABORT\n", 1)[1].split("\nEABORT", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 260)}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
