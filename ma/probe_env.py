#!/usr/bin/env python3
"""Read-only deep environment probe on worker-0 and worker-8."""
import base64, getpass, json, os, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw

REMOTE_PY = r"""
import glob, json, os, socket, subprocess

def run(cmd, timeout=15):
    try:
        p = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout.strip(), p.stderr.strip()
    except Exception as e:
        return -1, "", str(e)

out = {"hostname": socket.gethostname()}
for k, cmd in [
    ("npu_board_all", "npu-smi info -t board -i 0 2>&1"),
    ("npu_spid", "npu-smi info -t spid -i 0 2>&1 || true"),
    ("npu_topo", "npu-smi info -t topo 2>&1 | head -n 20 || true"),
    ("hccn_which", "which hccn_tool 2>&1 || true"),
    ("hccn_spid", "hccn_tool -i 0 -superpod_id -g 2>&1 || true"),
    ("hccn_ip0", "hccn_tool -i 0 -ip -g 2>&1 || true"),
    ("ip_a", "ip -4 -o addr show 2>&1 | head -n 20"),
    ("user_cfg", "ls -la /user/config 2>&1 | head -n 20"),
    ("rank_table", "cat /user/config/jobstart_hccl.json 2>/dev/null | head -c 1500 || ls /user/config/* 2>/dev/null | head -n 10"),
    ("cann_ls", "ls -ld /usr/local/Ascend /usr/local/Ascend/* /usr/local/Ascend/cann* 2>&1 | head -n 20"),
    ("bisheng", "find /usr/local/Ascend/cann-9.2.2 -maxdepth 4 -name bisheng 2>/dev/null | head -n 5"),
    ("tools", "cmake --version | head -n 1; g++ --version | head -n 1; git --version; python3 --version"),
    ("sfs_top", "ls -la /mnt/sfsturbo 2>&1 | head -n 30"),
    ("sfs_tilexr", "ls -la /mnt/sfsturbo/tilexr /mnt/sfsturbo/tilexr/workspaces 2>&1 | head -n 30"),
    ("clock_dir", "ls -la /home/ma-user/modelarts/user-job-dir/clock /home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z 2>&1 | head -n 30"),
    ("train_py_head", "head -n 40 /home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z/train.py 2>&1"),
    ("sdid_test", "python3 -c 'import ctypes, glob; print(glob.glob(\"/usr/local/Ascend/cann-9.2.2/*/lib64/libruntime.so\"))' 2>&1"),
]:
    rc, so, se = run(cmd)
    out[k] = so if so else (f"rc={rc} {se}" if se else f"rc={rc}")

print("__ENV_JSON__" + json.dumps(out, ensure_ascii=False))
"""

def main():
    job_text = (HERE / "job_page.txt").read_text(encoding="utf-8")
    parsed = mw.parse_job_text(job_text)
    key_file = mw.resolve_key_file(parsed, None, None)
    port_range = mw.parse_port_range("30000:30200")
    b64 = base64.b64encode(REMOTE_PY.encode("utf-8")).decode("ascii")
    cmd = f"python3 -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'"
    res = mw.run_remote(
        parsed=parsed,
        key_file=key_file,
        port_range=port_range,
        fallback_end=31000,
        exec_cmd=cmd,
        selected_workers=["worker-0", "worker-8"],
        timeout=60,
    )
    out = {
        "green_user": os.environ.get("USERNAME") or os.environ.get("USER") or getpass.getuser(),
        "all_ok": res.get("all_ok"),
        "workers": {},
    }
    for w in res.get("workers", []):
        so = w.get("stdout") or ""
        parsed_env = None
        for line in so.splitlines():
            if "__ENV_JSON__" in line:
                parsed_env = json.loads(line.split("__ENV_JSON__", 1)[1])
        out["workers"][w["name"]] = parsed_env if parsed_env is not None else {"ok": w.get("ok"), "err": w.get("error"), "tail": so[-400:]}
    print(json.dumps(out, ensure_ascii=False))
    if not res.get("all_ok"):
        sys.exit(1)

if __name__ == "__main__":
    main()
