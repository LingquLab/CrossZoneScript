"""Run a single read on A5 and collect bounded host-side SQ/CQ evidence."""

import argparse
import hashlib
from ipaddress import IPv4Address
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys

import paramiko

from deploy import LOCAL, REMOTE, REVISION, connect, password, remote_run

READ_SAVED = r"""
import json
from pathlib import Path
import re
import sys

case = Path(sys.argv[1]) / "diagnostic/fullmesh-read-simt-sge1-sq0-wrap0"
rows = {}
for log in sorted(case.glob("rank*.log")):
    text = log.read_text(errors="replace")
    fields = {}
    for key in ("staged_diff", "submitted_head", "read_payload", "status_substatus"):
        values = re.findall(re.escape(key) + r"=(-?\d+)", text)
        if values:
            fields[key] = [int(value) for value in values[:4]]
    rows[log.stem] = fields
print(json.dumps({"stage": "saved_trace", "ranks": rows}))
sys.exit(0 if len(rows) == 2 and all("staged_diff" in fields and "read_payload" in fields
                                     for fields in rows.values()) else 1)
"""

SOURCE_FILES = {
    "tools/urma_coalesce_bench/probe/main.cpp",
    "tools/urma_coalesce_bench/device/bench.cpp",
}
TILEXR_URL = "https://github.com/LingquLab/TileXR.git"
RUN = Path(__file__).with_name("run.sh").read_text(encoding="utf-8")
PREP = r"""
set -eo pipefail
umask 077
base=$1
job=$2
digest=$3
port=$4
stage=source
trap 'rc=$?; printf "stage=%s exit=%s\n" "$stage" "$rc"; exit "$rc"' ERR
cd "$job"
printf '%s  diagnostic-source.tar\n' "$digest" | sha256sum --check --status
cp -a --reflink=auto "$base/source" source
tar -xf diagnostic-source.tar -C source
cp -- "$base/cann-path.txt" cann-path.txt
ln -s "$base/install" install
stage=cann
source "$(cat cann-path.txt)" > cann.log 2>&1
stage=configure
cmake -S source/tools/urma_coalesce_bench -B build/urma_sgl \
  -DCMAKE_BUILD_TYPE=Release -DASCEND_HOME_PATH="$ASCEND_HOME_PATH" \
  -DTILEXR_INSTALL="$PWD/install" > configure.log 2>&1
stage=build
cmake --build build/urma_sgl --parallel 8 > build.log 2>&1
cmp "$base/build/urma_sgl/urma_coalesce_kernel.o" build/urma_sgl/urma_coalesce_kernel.o \
    >/dev/null 2>&1 && printf 'aiv_binary_equal=1\n' || printf 'aiv_binary_equal=0\n'
stage=probe
status=0
bash -c "$5" probe "$job" fullmesh-smoke diagnostic 127.0.0.1 0 "$port" || status=$?
python3 - <<'PY'
from pathlib import Path
import re
pattern = re.compile(r"TRACE rank=[01] (?:staged_diff=-?\d+ submitted_head=\d+|read_payload=[01])")
case = Path("diagnostic/fullmesh-read-simt-sge1-sq0-wrap0")
for p in sorted(case.glob("rank*.log")):
    for line in p.read_text(errors="replace").splitlines():
        if pattern.fullmatch(line):
            print(line)
PY
exit "$status"
"""


def get_source(branch, candidate, work):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
    try:
        if not (work / ".git").is_dir():
            subprocess.run(["git", "clone", "--depth", "12", "--branch", branch, TILEXR_URL, str(work)],
                           env=env, capture_output=True, check=True, timeout=95)
        def git(*args):
            return subprocess.run(["git", "-C", str(work), *args], env=env, capture_output=True,
                                  check=True, timeout=12).stdout
        if git("rev-parse", "HEAD").decode().strip() != candidate:
            raise SystemExit("stage=diagnostic_revision_mismatch")
        git("merge-base", "--is-ancestor", REVISION, candidate)
        changed = set(git("diff", "--name-only", REVISION, candidate).decode().splitlines())
        if not changed or not changed <= SOURCE_FILES:
            raise SystemExit("stage=diagnostic_diff_scope_mismatch")
        return git("archive", "--format=tar", candidate, "--", *sorted(changed))
    except (OSError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"stage=source_download error={type(exc).__name__}") from None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    host = str(IPv4Address(args["host"]))
    candidate = args["revision"]
    branch = args["branch"]
    port = args["port"]
    if not re.fullmatch(r"[a-f0-9]{40}", candidate) or not re.fullmatch(r"codex/[a-z0-9-]+", branch):
        parser.error("invalid branch or revision")
    if not 1024 <= port <= 65000:
        parser.error("invalid port")
    for name in ("paramiko", "paramiko.transport"):
        logging.getLogger(name).disabled = True
    job = REMOTE + "-diag-" + candidate[:8]
    secret = password()
    try:
        with paramiko.SSHClient() as client:
            connect(client, host, secret)
            if args.get("read_saved"):
                rc, stdout, _ = remote_run(client, ["timeout", "30", "python3", "-c", READ_SAVED, job], 38)
                if stdout:
                    print(stdout.decode().strip(), file=sys.stdout if rc == 0 else sys.stderr)
                return int(rc != 0)
            source = get_source(branch, candidate, LOCAL / f"tilexr-{candidate[:8]}")
            rc, _, _ = remote_run(client, ["mkdir", "-m", "700", "--", job], 12)
            if rc:
                raise SystemExit("stage=diagnostic_workspace_creation_failed")
            with client.open_sftp() as sftp:
                sftp.get_channel().settimeout(30)
                with sftp.open(job + "/diagnostic-source.tar", "wb") as remote:
                    remote.write(source)
            rc, stdout, stderr = remote_run(
                client, ["timeout", "--kill-after=10", "260", "bash", "-c", PREP, "diag",
                         REMOTE, job, hashlib.sha256(source).hexdigest(), str(port), RUN], 275,
            )
    except (OSError, paramiko.SSHException) as exc:
        raise SystemExit(f"stage=ssh error={type(exc).__name__}") from None
    (LOCAL / f"diag-{candidate[:8]}-{host}.log").write_bytes(stdout + b"\n" + stderr)
    lines = stdout.decode(errors="replace").splitlines()
    report = {"host": host, "parent": REVISION, "revision": candidate, "exit": rc,
              "aiv_binary_equal": "aiv_binary_equal=1" in lines,
              "stages": [line for line in lines if re.fullmatch(r"stage=[a-z_]+ exit=\d+", line)],
              "probes": [json.loads(line) for line in lines if line.startswith('{"stage":')],
              "traces": [line for line in lines if line.startswith("TRACE rank=")]}
    print(json.dumps(report, separators=(",", ":")), file=sys.stdout if rc == 0 else sys.stderr)
    return int(rc != 0)


if __name__ == "__main__":
    raise SystemExit(main())
