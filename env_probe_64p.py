import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys

TARGET_HOST = "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
TARGET_PORT = "31139"
TARGET_USER = "root"
WORKERS = [
    "10.129.106.45",
    "10.129.107.64",
    "10.129.107.153",
    "10.129.108.218",
    "10.129.105.119",
    "10.129.105.85",
    "10.129.105.57",
    "10.129.110.246",
]


def find_candidate_keys():
    home = Path.home()
    ssh_dir = home / ".ssh"
    ssh_files = []
    host_aliases = []
    candidates = []
    if ssh_dir.is_dir():
        for p in sorted(ssh_dir.iterdir()):
            if p.is_file():
                ssh_files.append(p.name)
                low = p.name.lower()
                if "huabei" in low and not low.endswith(".pub"):
                    candidates.append(str(p))
        cfg = ssh_dir / "config"
        if cfg.is_file():
            try:
                for line in cfg.read_text(encoding="utf-8", errors="ignore").splitlines():
                    s = line.strip()
                    if s.lower().startswith("host ") and "*" not in s:
                        host_aliases.extend(s.split()[1:])
            except Exception:
                pass
    for extra_dir in [home, home / "Downloads", home / ".ssh"]:
        if extra_dir.is_dir():
            for p in sorted(extra_dir.glob("*huabei*")):
                if p.is_file() and not p.name.lower().endswith(".pub"):
                    sp = str(p)
                    if sp not in candidates:
                        candidates.append(sp)
    return ssh_files, host_aliases[:30], candidates


REMOTE_SCRIPT = r"""
set +e
echo "===BASIC==="
hostname
uname -m
pwd
echo "===MOUNTS==="
df -h 2>/dev/null | grep -E "Filesystem|efs|sfs|ma-user|mnt|home|data|obs" | head -n 25
echo "===CANN==="
echo "ENV_ASCEND_HOME_PATH=${ASCEND_HOME_PATH:-}"
ls -d /usr/local/Ascend/ascend-toolkit/* /usr/local/Ascend/cann* /opt/*cann* /opt/dsv* /home/ma-user/modelarts/user-job-dir/* 2>/dev/null | head -n 40
find /usr/local/Ascend /opt /home/ma-user /mnt -maxdepth 4 -name "set_env.sh" 2>/dev/null | head -n 25
echo "===COMPILERS==="
command -v bisheng ld.lld g++ python3 2>/dev/null
g++ --version 2>/dev/null | head -n 1
bisheng --version 2>/dev/null | head -n 2
echo "===TILEXR==="
find /opt /usr/local /home /root /mnt -maxdepth 5 \( -name "libtile-comm.so" -o -name "DeepGEMM-Ascend*" -o -name "*TileXR*" -o -name "*tilexr*" \) 2>/dev/null | head -n 40
echo "===NPU==="
npu-smi info -l 2>/dev/null | head -n 30
echo "===GITHUB==="
curl -sI --connect-timeout 4 https://github.com 2>/dev/null | head -n 1 || echo "NO_DIRECT_GITHUB"
echo "===WORKERS==="
for ip in 10.129.106.45 10.129.107.64 10.129.107.153 10.129.108.218 10.129.105.119 10.129.105.85 10.129.105.57 10.129.110.246; do
  out=$(ssh -o BatchMode=yes -o ConnectTimeout=4 -o StrictHostKeyChecking=no "$ip" "hostname; npu-smi info -l 2>/dev/null | grep -c 'NPU ID'" 2>&1)
  rc=$?
  one=$(printf "%s" "$out" | tr '\n' ' ')
  echo "$ip rc=$rc $one"
done
"""


def run_ssh_probe(ssh_bin, key_path=None):
    cmd = [
        ssh_bin,
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=12",
        "-o", "StrictHostKeyChecking=no",
        "-p", TARGET_PORT,
    ]
    if key_path:
        cmd.extend(["-i", key_path])
    cmd.extend([f"{TARGET_USER}@{TARGET_HOST}", "bash -s"])
    try:
        proc = subprocess.run(
            cmd,
            input=REMOTE_SCRIPT,
            text=True,
            capture_output=True,
            timeout=65,
        )
        return {
            "key": Path(key_path).name if key_path else "(default)",
            "rc": proc.returncode,
            "stdout": proc.stdout[:24000],
            "stderr": proc.stderr[:2000],
        }
    except subprocess.TimeoutExpired as exc:
        return {
            "key": Path(key_path).name if key_path else "(default)",
            "rc": -1,
            "error": f"timeout: {exc}",
        }
    except Exception as exc:
        return {
            "key": Path(key_path).name if key_path else "(default)",
            "rc": -2,
            "error": str(exc),
        }


def main():
    ssh_bin = shutil.which("ssh")
    ssh_files, host_aliases, candidates = find_candidate_keys()
    result = {
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "ssh_bin": ssh_bin or "",
        "ssh_dir_files": ssh_files,
        "ssh_host_aliases": host_aliases,
        "candidate_key_names": [Path(k).name for k in candidates],
        "attempts": [],
    }
    if not ssh_bin:
        result["status"] = "NO_SSH"
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return

    try_keys = candidates + [None]
    for kp in try_keys:
        att = run_ssh_probe(ssh_bin, kp)
        result["attempts"].append(att)
        if att.get("rc") == 0:
            result["status"] = "CONNECTED"
            break
    else:
        result["status"] = "SSH_FAILED"

    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
