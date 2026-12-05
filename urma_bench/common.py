"""Shared SSH, occupancy check, source packaging, and build helpers for A5 hosts."""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
from pathlib import Path
import shlex
import subprocess
import tarfile

import paramiko


JOB_DIR = "/var/tmp/exp-urma-bench-connect-eb3252e"
SRC_DIR = Path(__file__).resolve().parent / "src"

PROBE_SH = r'''
set -eo pipefail
export LC_ALL=C
busy=()
npu_ok=1
for d in 0 1 2 3 4 5 6 7; do
    if ! out=$(timeout 6 npu-smi info -t proc-mem -i "$d" 2>/dev/null); then
        busy+=("$d")
        npu_ok=0
        continue
    fi
    if grep -Eq 'Process [Ii][Dd][[:space:]]*:' <<< "$out" || \
       ! grep -Eq "NPU ID[[:space:]]*:[[:space:]]*$d([[:space:]]|$)|No running processes found" <<< "$out"; then
        busy+=("$d")
    fi
done

shopt -s nullglob
cann=""
mapfile -t toolkits < <(printf '%s\n' /usr/local/Ascend/cann*/set_env.sh | sort -Vr)
for env_script in "${ASCEND_HOME_PATH:-/nonexistent}/set_env.sh" "${toolkits[@]}" \
    /usr/local/Ascend/ascend-toolkit/set_env.sh /usr/local/Ascend/ascend-toolkit/latest/set_env.sh; do
    if [[ -f "$env_script" ]]; then
        cann="$env_script"
        break
    fi
done

py_torch_npu=""
candidates=()
if command -v python3 >/dev/null 2>&1; then
    candidates+=("$(command -v python3)")
fi
for p in /home/anaconda3/envs/megamoe_zyx/bin/python3 /home/anaconda3/envs/v0818_64p/bin/python3 \
         /home/anaconda3/envs/dsv4_bf16/bin/python3 /home/anaconda3/bin/python3 \
         /usr/local/python*/bin/python3 /root/miniconda3/bin/python3 \
         /opt/conda/bin/python3 /usr/bin/python3; do
    [[ -x "$p" ]] && candidates+=("$p")
done
for sp in /home/anaconda3/lib/python*/site-packages/torch_npu \
          /home/anaconda3/envs/*/lib/python*/site-packages/torch_npu \
          /usr/local/python*/lib/python*/site-packages/torch_npu \
          /opt/conda/lib/python*/site-packages/torch_npu \
          /opt/conda/envs/*/lib/python*/site-packages/torch_npu \
          /root/miniconda3/envs/*/lib/python*/site-packages/torch_npu; do
    if [[ -d "$sp" ]]; then
        env_root="$(dirname "$(dirname "$(dirname "$(dirname "$sp")")")")"
        [[ -x "$env_root/bin/python3" ]] && candidates+=("$env_root/bin/python3")
    fi
done

if [[ -n "$cann" ]]; then
    source "$cann" >/dev/null 2>&1 || true
fi

declare -A seen=()
for p in "${candidates[@]}"; do
    rp=$(realpath "$p" 2>/dev/null || printf '%s' "$p")
    [[ -n "${seen[$rp]:-}" ]] && continue
    seen[$rp]=1
    if timeout 15 "$p" -c "import torch, torch_npu" >/dev/null 2>&1; then
        py_torch_npu="$p"
        break
    fi
done

containers=""
if [[ -z "$py_torch_npu" ]] && command -v docker >/dev/null 2>&1; then
    containers=$(timeout 5 docker ps --format '{{.Names}}|{{.Image}}' 2>/dev/null | head -n 8 | paste -sd ';' - || true)
fi

rootinfo=0
[[ -r /etc/hccl_rootinfo.json ]] && rootinfo=1
has_gxx=0
command -v g++ >/dev/null 2>&1 && has_gxx=1

python3 - "$npu_ok" "${busy[*]:-}" "$cann" "$py_torch_npu" "$rootinfo" "$has_gxx" "$containers" <<'PY'
import json, sys
npu_ok = sys.argv[1] == "1"
busy = [int(x) for x in sys.argv[2].split() if x.strip()]
print(json.dumps({
    "npu_ok": npu_ok,
    "idle": npu_ok and len(busy) == 0,
    "busy_devices": busy,
    "cann": sys.argv[3],
    "py_torch_npu": sys.argv[4],
    "rootinfo": sys.argv[5] == "1",
    "has_gxx": sys.argv[6] == "1",
    "containers": sys.argv[7],
}, separators=(",", ":")))
PY
'''

BUILD_SH = r'''
set -eo pipefail
umask 077
job=$1
digest=$2
cd "$job"
stage=verify_archive
trap 'rc=$?; printf "{\"stage\":\"%s\",\"exit\":%s}\n" "$stage" "$rc"; exit "$rc"' ERR

if [[ -s built-sha256.txt ]] && [[ "$(cat built-sha256.txt)" = "$digest" ]] && [[ -s urma_bench_connect.so ]]; then
    printf '{"stage":"built_existing","exit":0,"so_sha256":"%s"}\n' "$(sha256sum urma_bench_connect.so | awk '{print $1}')"
    exit 0
fi

printf '%s  source.tar.gz\n' "$digest" | sha256sum --check --status
stage=extract
tar -xzf source.tar.gz
chmod +x build_connect_probe.sh probe_connect.py

stage=cann_setup
shopt -s nullglob
cann=""
mapfile -t toolkits < <(printf '%s\n' /usr/local/Ascend/cann*/set_env.sh | sort -Vr)
for env_script in "${ASCEND_HOME_PATH:-/nonexistent}/set_env.sh" "${toolkits[@]}" \
    /usr/local/Ascend/ascend-toolkit/set_env.sh /usr/local/Ascend/ascend-toolkit/latest/set_env.sh; do
    if [[ -f "$env_script" ]]; then
        cann="$env_script"
        printf '%s\n' "$cann" > cann-path.txt
        source "$cann" > cann.log 2>&1
        break
    fi
done
test -s cann-path.txt

stage=compile
bash ./build_connect_probe.sh "$job/urma_bench_connect.so" > build.log 2>&1
test -s "$job/urma_bench_connect.so"
printf '%s\n' "$digest" > built-sha256.txt
printf '{"stage":"built","exit":0,"so_sha256":"%s"}\n' "$(sha256sum urma_bench_connect.so | awk '{print $1}')"
'''


def silence_paramiko() -> None:
    for name in ("paramiko", "paramiko.transport"):
        logging.getLogger(name).disabled = True


def password() -> str:
    script = """$ErrorActionPreference = 'Stop'
$path = Join-Path $env:LOCALAPPDATA 'GreenSSH/a5-urma-sgl.ssh.xml'
$credential = Import-Clixml -LiteralPath $path
if ($credential.UserName -cne 'root' -or $credential.Password.Length -eq 0) { exit 4 }
$bytes = [Text.Encoding]::UTF8.GetBytes($credential.GetNetworkCredential().Password)
try { [Console]::OpenStandardOutput().Write($bytes, 0, $bytes.Length) }
finally { [Array]::Clear($bytes, 0, $bytes.Length) }
"""
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        timeout=15,
    )
    if result.returncode or not result.stdout:
        raise SystemExit("credential_file=unreadable_for_bridge_account")
    return result.stdout.decode("utf-8")


def connect(client: paramiko.SSHClient, host: str, secret: str, retries: int = 3) -> None:
    import time
    key_dir = Path.home() / ".ssh"
    system_dir = Path(os.environ.get("ProgramData", "C:/ProgramData")) / "ssh"
    for keyfile in (key_dir / "known_hosts", system_dir / "ssh_known_hosts"):
        if keyfile.is_file():
            client.load_system_host_keys(str(keyfile))
    client.set_missing_host_key_policy(paramiko.RejectPolicy())
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            client.connect(
                host,
                username="root",
                password=secret,
                look_for_keys=False,
                allow_agent=False,
                timeout=8,
                banner_timeout=8,
                auth_timeout=8,
            )
            return
        except (OSError, paramiko.SSHException) as exc:
            last_exc = exc
            if attempt + 1 < retries:
                time.sleep(3 * (attempt + 1))
    assert last_exc is not None
    raise last_exc


def remote_run(client: paramiko.SSHClient, argv: list[str], timeout: int, max_bytes: int = 65536) -> tuple[int, bytes, bytes]:
    stdin, stdout, stderr = client.exec_command(shlex.join(argv), timeout=timeout)
    stdin.close()
    output = stdout.read(max_bytes)
    errors = stderr.read(max_bytes)
    return stdout.channel.recv_exit_status(), output, errors


def make_source_tarball(dst_tar: Path) -> tuple[Path, str]:
    dst_tar.parent.mkdir(parents=True, exist_ok=True)
    files = sorted(p for p in SRC_DIR.iterdir() if p.is_file())
    if not files:
        raise RuntimeError(f"no source files found in {SRC_DIR}")
    with tarfile.open(dst_tar, "w:gz", compresslevel=6) as tf:
        for path in files:
            raw = path.read_bytes()
            if path.suffix in {".sh", ".py", ".hpp", ".cpp"}:
                raw = raw.replace(b"\r\n", b"\n")
            info = tarfile.TarInfo(name=path.name)
            info.size = len(raw)
            info.mode = 0o755 if path.suffix in {".sh", ".py"} else 0o644
            info.mtime = 0
            info.uid = 0
            info.gid = 0
            info.uname = "root"
            info.gname = "root"
            tf.addfile(info, io.BytesIO(raw))
    digest = hashlib.sha256(dst_tar.read_bytes()).hexdigest()
    return dst_tar, digest


def probe_host(host: str, secret: str) -> dict:
    try:
        with paramiko.SSHClient() as client:
            connect(client, host, secret)
            rc, out, err = remote_run(client, ["bash", "-c", PROBE_SH], 45)
            text = out.decode(errors="replace").strip()
            lines = [ln for ln in text.splitlines() if ln.startswith("{")]
            if rc == 0 and lines:
                info = json.loads(lines[-1])
                info["host"] = host
                info["ssh_ok"] = True
                return info
            return {
                "host": host,
                "ssh_ok": True,
                "idle": False,
                "error": f"probe_rc={rc}",
                "stderr_tail": err.decode(errors="replace").strip()[-300:],
            }
    except (OSError, paramiko.SSHException) as exc:
        return {"host": host, "ssh_ok": False, "idle": False, "error": type(exc).__name__}


def upload_and_build_host(host: str, secret: str, archive: Path, digest: str, log_dir: Path) -> dict:
    stage = "ssh"
    try:
        with paramiko.SSHClient() as client:
            connect(client, host, secret)
            stage = "mkdir"
            rc, _, _ = remote_run(client, ["mkdir", "-p", "-m", "700", "--", JOB_DIR], 15)
            if rc != 0:
                return {"host": host, "ok": False, "stage": stage, "exit": rc}
            stage = "check_existing"
            chk = 'test -s "$1/built-sha256.txt" && test "$(cat "$1/built-sha256.txt")" = "$2" && test -s "$1/urma_bench_connect.so"'
            rc, _, _ = remote_run(client, ["bash", "-c", chk, "chk", JOB_DIR, digest], 15)
            if rc != 0:
                stage = "upload"
                with client.open_sftp() as sftp:
                    sftp.get_channel().settimeout(60)
                    sftp.put(str(archive), f"{JOB_DIR}/source.tar.gz")
            stage = "build"
            rc, out, err = remote_run(
                client,
                ["timeout", "--kill-after=10", "120", "flock", "-n", f"{JOB_DIR}/build.lock",
                 "bash", "-c", BUILD_SH, "build", JOB_DIR, digest],
                135,
            )
            log_dir.mkdir(parents=True, exist_ok=True)
            (log_dir / f"build-{host}.log").write_bytes(out + b"\n" + err)
            lines = [ln for ln in out.decode(errors="replace").splitlines() if ln.startswith("{")]
            if lines:
                res = json.loads(lines[-1])
            else:
                res = {"stage": stage, "exit": rc}
            res["host"] = host
            res["ok"] = (rc == 0 and res.get("exit") == 0)
            if not res["ok"]:
                _, blog, _ = remote_run(client, ["tail", "-n", "40", f"{JOB_DIR}/build.log"], 15)
                res["build_log_tail"] = blog.decode(errors="replace").strip()[-1200:]
            return res
    except (OSError, paramiko.SSHException) as exc:
        return {"host": host, "ok": False, "stage": stage, "error": type(exc).__name__}
