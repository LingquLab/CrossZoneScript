"""Send the reviewed Markdown and pack the SST logs in the green zone."""

import json
from pathlib import Path
import shlex
import subprocess

from lr8 import SSH


def main():
    root = Path(__file__).resolve().parent
    packer = root / "pack_switch_logs_remote.py"
    documents = (root / "switch-log-documents.zip").read_bytes()
    remote = shlex.join(["python3", "-B", "-c", packer.read_text(encoding="utf-8")])
    result = subprocess.run([*SSH, remote], input=documents, capture_output=True, timeout=850)
    Path("switch-log-archive.stderr").write_bytes(result.stderr)
    if result.returncode:
        summary = {"ssh_or_pack_exit": result.returncode,
                   "permission_denied": b"permission denied" in result.stderr.lower(),
                   "host_key_failed": b"host key verification failed" in result.stderr.lower()}
    else:
        summary = json.loads(result.stdout)
    Path("switch-log-archive.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, separators=(",", ":")))


if __name__ == "__main__":
    main()
