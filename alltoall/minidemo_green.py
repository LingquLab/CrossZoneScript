"""Dispatch SST reproduction and reduction jobs to the green simulator host."""

import argparse
import io
import json
from pathlib import Path
import shlex
import subprocess
import tarfile

from lr8 import SSH


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    request = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    files = ("sst_green_image.py", "minidemo_remote.py", "minidemo_probe_case.py", "minidemo_aicore.cpp",
             "minidemo_check.py", "minidemo_pack.py", "minidemo_README.md")
    payload = io.BytesIO()
    with tarfile.open(fileobj=payload, mode="w") as archive:
        for name in files:
            archive.add(Path(__file__).with_name(name), arcname=name)
        data = json.dumps(request).encode("utf-8")
        item = tarfile.TarInfo("request.json")
        item.size = len(data)
        archive.addfile(item, io.BytesIO(data))
    if "probes" in request:
        remote_entry = "minidemo_pack.py"
    elif "probe" in request:
        remote_entry = "minidemo_probe_case.py"
    else:
        remote_entry = "minidemo_remote.py"
    command = """set -euo pipefail
stage=$(mktemp -d /opt/tilexr-sst-minidemo-code.XXXXXXXX)
trap 'rm -rf -- "$stage"' EXIT
tar -xf - -C "$stage"
python3 -B "$stage/$1" "$stage/request.json"
"""
    result = subprocess.run([*SSH, shlex.join(["bash", "-c", command, "sst", remote_entry])],
                            input=payload.getvalue(), capture_output=True, timeout=1690)
    Path("minidemo-remote.stderr").write_bytes(result.stderr)
    if result.returncode:
        tail = result.stderr.decode(errors="replace").strip().splitlines()[-2:]
        print(json.dumps({"ssh_or_infra_exit": result.returncode, "error": tail}, separators=(",", ":")))
    else:
        print(json.dumps(json.loads(result.stdout), separators=(",", ":")))


if __name__ == "__main__":
    main()
