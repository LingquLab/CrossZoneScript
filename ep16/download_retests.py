"""Copy the completed 16P retests from the bench server to the green workstation."""

import json
import logging
import os
from pathlib import Path, PurePosixPath
import shlex
import shutil
import sys
import tarfile
import tempfile

import paramiko

from deploy import REMOTE_ROOT, connect, run
from dpapi import dpapi_transform
from launch_legacy import remote_argv
from resume_deploy import FIRST, SECOND

DESTINATION = Path(r"D:\00_项目\02_moonep_URAM\test1204 16p测试")
RUNS = {
    "4d23834": ("legacy-4d23834-98975183bc/ep16-results-1e92356a40",),
    "a0e240c": (
        "ep16-deploy-c2f5bbe4e6/ep16-recovery-b0b974467f",
        "ep16-deploy-c2f5bbe4e6/ep16-results-ed3c349aae",
    ),
}
INCLUDE_BY_RUN = {}
INVENTORY = r"""
import json
import os
from pathlib import Path
import sys
root = Path(sys.argv[1])
if not root.is_dir():
    sys.exit(3)
files = size = 0
for name in sys.argv[2:]:
    target = root / name
    if target.is_symlink() or not target.exists():
        sys.exit(4)
    if target.is_file():
        files += 1
        size += target.stat().st_size
        continue
    for directory, folders, names in os.walk(target):
        for folder in folders:
            if (Path(directory) / folder).is_symlink():
                sys.exit(4)
        for item in names:
            path = Path(directory) / item
            if path.is_symlink() or not path.is_file():
                sys.exit(4)
            files += 1
            size += path.stat().st_size
print(json.dumps({"files": files, "bytes": size}))
"""


def extract(stream, destination):
    counts = {"files": 0, "bytes": 0}
    with tarfile.open(fileobj=stream, mode="r|gz") as archive:
        for member in archive:
            path = PurePosixPath(member.name)
            if path.is_absolute() or any(
                part in (".", "..") or any(char in part for char in '\\:*?"<>|') or part.endswith((" ", "."))
                for part in path.parts
            ):
                raise ValueError("invalid path in result archive")
            target = destination.joinpath(*path.parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.isfile() and path.parts:
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(member) as source, target.open("xb") as output:
                    shutil.copyfileobj(source, output, length=1024 * 1024)
                size = target.stat().st_size
                if size != member.size:
                    raise OSError("incomplete result file")
                counts["files"] += 1
                counts["bytes"] += size
            else:
                raise ValueError("unsupported entry in result archive")
    return counts


def transfer(client, entry, remote_path, destination, includes=(".",)):
    inventory = remote_argv(entry, FIRST,
                            shlex.join(["timeout", "45", "python3", "-c", INVENTORY, remote_path, *includes]))
    status, output = run(client, inventory, 52)
    if status:
        raise OSError(f"result inventory failed with status {status}")
    expected = json.loads(next(line for line in output.splitlines() if line.startswith("{")))
    if not expected["files"]:
        raise ValueError("result directory is empty")
    if destination.exists():
        raise FileExistsError("destination result directory already exists")
    if shutil.disk_usage(destination.parent).free < expected["bytes"]:
        raise OSError("insufficient destination disk space")
    partial = Path(tempfile.mkdtemp(prefix=f".{destination.name}-partial-", dir=destination.parent))
    pipeline = 'set -o pipefail; tar --hard-dereference -C "$1" -cf - -- "${@:2}" | gzip -1'
    args = ["timeout", "-k", "10s", "1700s", "bash", "-c", pipeline, "--", remote_path, *includes]
    _, stdout, stderr = client.exec_command(remote_argv(entry, FIRST, shlex.join(args)), timeout=100)
    try:
        observed = extract(stdout, partial)
        while stdout.read(128 * 1024):
            pass
        if stdout.channel.recv_exit_status() or observed != expected:
            raise OSError("transfer did not match the remote file count and size")
        partial.rename(destination)
    finally:
        stdout.close()
        stderr.close()
    return observed


def main():
    logging.getLogger("paramiko").disabled = True
    logging.getLogger("paramiko.transport").disabled = True
    store = Path(os.environ["LOCALAPPDATA"]) / "GreenSSH" / "credentials.dpapi"
    credentials = json.loads(dpapi_transform(store.read_bytes(), encrypt=False))
    connection_errors = []
    for entry in (FIRST, SECOND):
        try:
            client = connect(entry, credentials[entry])
            break
        except (OSError, paramiko.SSHException) as error:
            connection_errors.append({"host": entry, "error": type(error).__name__})
    else:
        print(json.dumps({"stage": "connect", "attempts": connection_errors}), file=sys.stderr)
        return 1
    downloads = []
    active = None
    try:
        destination = Path("\\\\?\\" + str(DESTINATION))
        destination.mkdir(parents=True, exist_ok=True)
        with client:
            for revision, paths in RUNS.items():
                subdirectory = destination / revision
                subdirectory.mkdir(exist_ok=True)
                for relative in paths:
                    active = PurePosixPath(relative).name
                    counts = transfer(client, entry, f"{REMOTE_ROOT}/{relative}", subdirectory / active,
                                      INCLUDE_BY_RUN.get(relative, (".",)))
                    downloads.append({"revision": revision, "directory": active, **counts})
    except (OSError, ValueError, StopIteration, tarfile.TarError, paramiko.SSHException) as error:
        print(json.dumps({"destination": str(DESTINATION), "finished": downloads, "failed_directory": active,
                          "error": type(error).__name__, "winerror": getattr(error, "winerror", None)},
                         ensure_ascii=True), file=sys.stderr)
        return 1
    print(json.dumps({"destination": str(DESTINATION), "downloads": downloads}, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
