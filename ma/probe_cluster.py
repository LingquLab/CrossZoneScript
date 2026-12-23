#!/usr/bin/env python3
"""Read-only probe of ModelArts 16-worker cluster topology, superpod grouping, processes, and environment."""
import json
import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw

REMOTE_PY = r"""
import glob, json, os, re, socket, subprocess

def run(cmd, timeout=10):
    try:
        p = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout.strip(), p.stderr.strip()
    except Exception as e:
        return -1, "", str(e)

out = {
    "hostname": socket.gethostname(),
    "npu_count": len(glob.glob("/dev/davinci[0-9]*")),
}

# Safe env subset
safe_env = {}
for k in ("MA_JOB_NAME", "MA_JOB_START_TIME", "VC_WORKER_NUM", "MA_NUM_HOSTS",
          "ASCEND_HOME_PATH", "ASCEND_TOOLKIT_HOME", "HCCL_SUPER_POD_ID", "RANK_TABLE_FILE"):
    if k in os.environ:
        safe_env[k] = os.environ[k]
out["env"] = safe_env

# Superpod / topology discovery
sp_info = {}
for label, cmd in [
    ("sp_id_smi", "npu-smi info -t topo 2>/dev/null | head -n 5"),
    ("board0", "npu-smi info -t board -i 0 2>/dev/null | grep -iE 'super|pod|chassis|server|node|product|chip|slot|die' | head -n 20"),
    ("spid_hccn", "hccn_tool -i 0 -superpod_id -g 2>/dev/null || true"),
    ("hccn_ip0", "hccn_tool -i 0 -ip -g 2>/dev/null || true"),
    ("hccn_ip7", "hccn_tool -i 7 -ip -g 2>/dev/null || true"),
    ("server_id", "cat /etc/hccn.conf 2>/dev/null | grep -iE 'super|pod|address_0' | head -n 5 || true"),
    ("eth0_ip", "ip -4 -o addr show eth0 2>/dev/null | awk '{print $4}'"),
]:
    rc, so, se = run(cmd)
    if so:
        sp_info[label] = so
out["topo"] = sp_info

# Inspect /proc for train.py and any NPU/python/bench processes
train_procs = []
other_py = []
for pid_str in os.listdir("/proc"):
    if not pid_str.isdigit():
        continue
    pid = int(pid_str)
    if pid == os.getpid():
        continue
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes() if False else open(f"/proc/{pid}/cmdline", "rb").read()
        argv = [a.decode("utf-8", "replace") for a in raw.split(b"\x00") if a]
        if not argv:
            continue
        joined = " ".join(argv)
        if "train.py" in joined or "urma" in joined or "tilexr" in joined:
            stat = open(f"/proc/{pid}/stat", "r").read()
            ppid = int(stat.rsplit(")", 1)[1].split()[1])
            try:
                cwd = os.readlink(f"/proc/{pid}/cwd")
            except Exception:
                cwd = ""
            # Check if parent is shell/wrapper
            try:
                p_raw = open(f"/proc/{ppid}/cmdline", "rb").read()
                p_argv = [a.decode("utf-8", "replace") for a in p_raw.split(b"\x00") if a]
            except Exception:
                p_argv = []
            train_procs.append({"pid": pid, "ppid": ppid, "cwd": cwd, "argv": argv[:12], "parent_argv": p_argv[:8]})
        elif any(k in argv[0] for k in ("python", "bash", "sh")) and any(k in joined for k in ("clock", "keep", "alive", "torch", "npu", "ascend")):
            if "modelarts" not in joined and "sshd" not in joined and "jupyter" not in joined:
                other_py.append({"pid": pid, "argv": argv[:8]})
    except Exception:
        continue
out["train_procs"] = train_procs
out["other_procs"] = other_py[:10]

# Check npu-smi processes section
rc, so, _ = run("npu-smi info 2>/dev/null | awk '/Process id/{flag=1} flag'")
if so:
    lines = [ln.strip() for ln in so.splitlines() if ln.strip() and not set(ln.strip()) <= set("+=|- ")]
    out["npu_proc_lines"] = lines[:20]

# On worker-0 (or whenever hostname ends in -0 / worker-0), check CANN and NFS
if out["hostname"].endswith("-0"):
    _, cann_ls, _ = run("ls -d /usr/local/Ascend/* /usr/local/Ascend/ascend-toolkit/* /usr/local/Ascend/cann* 2>/dev/null | head -n 30")
    _, bisheng, _ = run("find /usr/local/Ascend -maxdepth 5 -name bisheng 2>/dev/null | head -n 10")
    _, nfs_df, _ = run("df -Th 2>/dev/null | grep -iE 'nfs|sfs|efs|lustre|ceph' || true")
    _, sfs_ls, _ = run("ls -la /mnt/sfsturbo /mnt/sfsturbo/tilexr /mnt/sfsturbo/tilexr/workspaces 2>/dev/null | head -n 40 || true")
    _, job_ls, _ = run("ls -la /home/ma-user/modelarts/user-job-dir 2>/dev/null | head -n 30 || true")
    _, gh_check, _ = run("git --version; cmake --version | head -n 1")
    out["worker0_env"] = {
        "cann": cann_ls.splitlines(),
        "bisheng": bisheng.splitlines(),
        "nfs_df": nfs_df.splitlines(),
        "sfs_ls": sfs_ls.splitlines(),
        "job_dir": job_ls.splitlines(),
        "tools": gh_check.splitlines(),
    }

print("__PROBE_JSON__" + json.dumps(out, ensure_ascii=False))
"""

def main():
    job_text = (HERE / "job_page.txt").read_text(encoding="utf-8")
    parsed = mw.parse_job_text(job_text)
    key_file = mw.resolve_key_file(parsed, None, None)
    port_range = mw.parse_port_range("30000:30200")
    # Build one-line python command
    import base64
    b64 = base64.b64encode(REMOTE_PY.encode("utf-8")).decode("ascii")
    cmd = f"python3 -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'"
    res = mw.run_remote(
        parsed=parsed,
        key_file=key_file,
        port_range=port_range,
        fallback_end=31000,
        exec_cmd=cmd,
        selected_workers=None,
        timeout=90,
    )
    summary = {
        "all_ok": res.get("all_ok"),
        "worker_count": res.get("worker_count"),
        "elapsed_s": res.get("elapsed_s"),
        "shared_nfs_mounts": res.get("shared_nfs_mounts"),
        "workers": [],
    }
    for w in res.get("workers", []):
        entry = {
            "name": w.get("name"),
            "ip": w.get("ip"),
            "ssh_target": w.get("ssh_target"),
            "ssh_port": w.get("ssh_port"),
            "discovery": w.get("discovery"),
            "ok": w.get("ok"),
            "exit_code": w.get("exit_code"),
        }
        so = w.get("stdout") or ""
        parsed_probe = None
        for line in so.splitlines():
            if "__PROBE_JSON__" in line:
                try:
                    parsed_probe = json.loads(line.split("__PROBE_JSON__", 1)[1])
                except Exception as exc:
                    entry["parse_error"] = str(exc)
        if parsed_probe is not None:
            entry["probe"] = parsed_probe
        else:
            entry["stdout_tail"] = so[-500:]
            if w.get("stderr"):
                entry["stderr_tail"] = w["stderr"][-300:]
        summary["workers"].append(entry)
    print(json.dumps(summary, ensure_ascii=False))
    if not res.get("all_ok"):
        sys.exit(1)

if __name__ == "__main__":
    main()
