"""Run the replay archive packer on green and return the archive receipt."""

import io
import json
from pathlib import Path
import shlex
import subprocess
import tarfile

from lr8 import SSH


def main():
    source = Path(__file__).resolve().parent
    payload = io.BytesIO()
    with tarfile.open(fileobj=payload, mode="w") as archive:
        for name in ("pack_replay_remote.py", "pack_switch_logs_remote.py", "sst-replay-readme.md"):
            archive.add(source / name, arcname=name)
    script = (
        'set -euo pipefail\n'
        'stage=$(mktemp -d /opt/tilexr-sst-replay-pack.XXXXXXXX)\n'
        'trap \'rm -rf -- "$stage"\' EXIT\n'
        'tar -xf - -C "$stage"\n'
        'python3 -B "$stage/pack_replay_remote.py"\n'
    )
    result = subprocess.run([*SSH, shlex.join(["bash", "-c", script])],
                            input=payload.getvalue(), capture_output=True, timeout=1070)
    Path("replay-archive.stderr").write_bytes(result.stderr)
    if result.returncode:
        lines = result.stderr.decode(errors="replace").splitlines()
        summary = {"exit": result.returncode, "error": lines[-1][:400] if lines else None}
    else:
        summary = json.loads(result.stdout)
    Path("replay-archive.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, separators=(",", ":")))


if __name__ == "__main__":
    main()
