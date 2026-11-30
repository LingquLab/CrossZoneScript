"""Stage a pinned TileXR build and collect the T3 benchmark via the green SSH alias."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory

ORIGIN = "https://github.com/LingquLab/TileXR.git"
DEPS = ("3rdparty/picojson", "3rdparty/spdlog")
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
       "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=4"]


def bundle(revision, staging, log):
    repo = staging / "TileXR"

    def git(*args, output=False):
        with log.open("ab") as errors:
            run = subprocess.run(["git", "-C", str(repo), *args],
                                 stdout=subprocess.PIPE if output else errors,
                                 stderr=errors, timeout=420, check=True)
        return run.stdout.decode().strip() if output else None

    repo.mkdir()
    git("init", "-q")
    git("remote", "add", "origin", ORIGIN)
    git("fetch", "--no-tags", "--depth=1", "origin", revision)
    if git("rev-parse", "FETCH_HEAD", output=True) != revision:
        raise ValueError("source commit mismatch")
    git("-c", "core.autocrlf=false", "checkout", "--detach", revision)
    git("submodule", "update", "--init", "--depth", "1", "--", *DEPS)
    submodules = {}
    archive = staging / "tilexr.tar.gz"
    with tarfile.open(archive, "w:gz", compresslevel=3) as combined:
        for relative in ("", *DEPS):
            source = repo / relative
            part = staging / "part.tar"
            if relative:
                submodule = git("ls-tree", revision, "--", relative, output=True).split()[2]
                with log.open("ab") as errors:
                    head = subprocess.check_output(["git", "-C", str(source), "rev-parse", "HEAD"],
                                                   stderr=errors, timeout=15).decode().strip()
                if head != submodule:
                    raise ValueError(f"submodule mismatch: {relative}")
                submodules[relative] = head
            prefix = [f"--prefix={relative}/"] if relative else []
            with log.open("ab") as errors:
                subprocess.run(["git", "-C", str(source), "archive", "--output", str(part),
                                *prefix, "HEAD"], stderr=errors, check=True, timeout=120)
            with tarfile.open(part) as contents:
                for member in contents:
                    combined.addfile(member, contents.extractfile(member) if member.isfile() else None)
    return archive, submodules


def digest(path):
    with path.open("rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest()


def download(ssh, root, filename, directory, sha, size):
    target = directory / filename
    temporary = target.with_suffix(target.suffix + ".part")
    with temporary.open("wb") as output, (directory / "transfer.log").open("ab") as errors:
        subprocess.run(ssh + [f'cat {root}/{filename}'], stdout=output, stderr=errors, check=True, timeout=1200)
    if temporary.stat().st_size != size or digest(temporary) != sha:
        raise ValueError(f"archive integrity check failed: {filename}")
    temporary.replace(target)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    parser.add_argument("--meter-child", action="store_true", help=argparse.SUPPRESS)
    options = parser.parse_args()
    args = json.loads(options.args_file.read_text())
    if not options.meter_child:
        hapi = shutil.which("hapi")
        if hapi:
            session = args["session"]
            try:
                can_attach = subprocess.run([hapi, "job", "list", session], capture_output=True,
                                            timeout=8).returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                can_attach = False
            if can_attach:
                return subprocess.run([
                    hapi, "job", "run", session, "combine-ht-t3-fp8-1",
                    "--label", "public_fp8_1 Combine HT T3", "--progress", "unknown", "--",
                    sys.executable, str(Path(__file__).resolve()), "--args-file",
                    str(options.args_file.resolve()), "--meter-child",
                ]).returncode
    host, revision, run = (args[key] for key in ("host", "revision", "run"))
    if not re.fullmatch("[a-zA-Z0-9_-]+", host) or not re.fullmatch("[0-9a-f]{40}", revision):
        raise ValueError("invalid SSH alias or revision")
    if not re.fullmatch(r"tilexr-t3-[0-9a-f-]+", run):
        raise ValueError("invalid run directory")
    wait_seconds = int(args["wait_seconds"])
    os.environ["GIT_TERMINAL_PROMPT"] = "0"

    directory = Path(os.environ["LOCALAPPDATA"]) / "CrossZone" / "tilexr" / run
    directory.mkdir(parents=True, exist_ok=False)
    root = f'"$HOME/.cache/{run}"'
    ssh = SSH + [host]
    previous = args.get("resume_from")
    with (directory / "transfer.log").open("ab") as errors:
        if previous:
            if not re.fullmatch(r"tilexr-t3-[0-9a-f-]+", previous):
                raise ValueError("invalid previous run directory")
            previous_root = f'"$HOME/.cache/{previous}"'
            reply = subprocess.check_output(ssh + [f'sha256sum {previous_root}/source.tar.gz'],
                                            stderr=errors, timeout=90)
            source_digest = reply.decode().split()[0]
            submodules = args["submodules"]
            subprocess.run(ssh + [f'umask 077 && mkdir {root}'], stdout=errors, stderr=errors,
                           check=True, timeout=30)
        else:
            with TemporaryDirectory() as staging:
                archive, submodules = bundle(revision, Path(staging), directory / "source.log")
                source_digest = digest(archive)
                with archive.open("rb") as source:
                    subprocess.run(ssh + [f'umask 077 && mkdir -p "$HOME/.cache" && mkdir {root} && cat > {root}/source.tar.gz'],
                                   stdin=source, stdout=errors, stderr=errors, check=True, timeout=600)
        names = ["retry_idle.py"] if previous else ["rootinfo.py", "retry_idle.py"]
        for name in names:
            payload = Path(__file__).with_name(name).read_bytes()
            subprocess.run(ssh + [f'cat > {root}/{name}'], input=payload,
                           stdout=errors, stderr=errors, check=True, timeout=60)
    script = Path(__file__).with_name("remote.sh").read_bytes()
    remote_args = shlex.join((source_digest, str(wait_seconds), previous or ""))
    with (directory / "remote.stdout").open("wb") as output, (directory / "remote.stderr").open("wb") as errors:
        command = ssh + [f'cd {root} && cat > remote.sh && timeout --kill-after=30 72000 bash remote.sh {remote_args}']
        subprocess.run(command, input=script, stdout=output, stderr=errors, check=True, timeout=72200)
    with (directory / "transfer.log").open("ab") as errors:
        reply = subprocess.check_output(ssh + [f'cat {root}/summary.json'], stderr=errors, timeout=60)
    summary = json.loads(reply)
    for filename, info in summary["archives"].items():
        if filename not in ("measurements.tar.gz", "typical-trace.tar.gz"):
            raise ValueError("unexpected archive name")
        download(ssh, root, filename, directory, info["sha256"], info["bytes"])
    summary.update(revision=revision, submodules=submodules, host_alias=host,
                   source_archive_sha256=source_digest, green_directory=str(directory))
    (directory / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, separators=(",", ":")))


if __name__ == "__main__":
    raise SystemExit(main())
