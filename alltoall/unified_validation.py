"""Build an immutable TileXR candidate in an isolated SST container on server 30."""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile

REPOSITORY = "https://github.com/LingquLab/TileXR.git"
INPUT_REVISION = "285ac4e9e87048de2add81091f15fdbb20605aa7"
IMAGE = "sha256:19e063d4eebab9785ad24b175ee1567dfb24c1180698f67fe0ab32a731a19cd5"
SSH = [
    "ssh", "-T", "-o", "BatchMode=yes", "-o", "PreferredAuthentications=publickey",
    "-o", "StrictHostKeyChecking=yes", "-o", "UpdateHostKeys=no", "-o", "ConnectTimeout=10",
    "-o", "ConnectionAttempts=1", "green-sst-30",
]
SCRIPT_DIR = Path(__file__).resolve().parent


def run(arguments, log, timeout, **kwargs):
    with log.open("ab") as output:
        subprocess.run(arguments, stderr=output, check=True, timeout=timeout, **kwargs)


def git(repository, *arguments):
    return subprocess.check_output(
        ["git", "-C", str(repository), *arguments], text=True, timeout=30
    ).strip()


def stage(revision, workspace, log):
    source = workspace / "source"
    source.mkdir()
    run(["git", "init", "--quiet", str(source)], log, 30, stdout=subprocess.DEVNULL)
    run(["git", "-C", str(source), "fetch", "--quiet", "--no-tags", REPOSITORY, revision, INPUT_REVISION],
        log, 240, stdout=subprocess.DEVNULL)
    if git(source, "rev-parse", revision + "^{commit}") != revision:
        raise ValueError("TileXR revision mismatch")
    run(["git", "-C", str(source), "checkout", "--quiet", "--detach", revision],
        log, 120, stdout=subprocess.DEVNULL)
    run(["git", "-C", str(source), "submodule", "update", "--init", "--", "3rdparty/spdlog", "3rdparty/picojson"],
        log, 300, stdout=subprocess.DEVNULL)
    payload_root = workspace / "payload"
    payload_root.mkdir()
    source_lock = payload_root / "source-lock"
    memory_lock = payload_root / "memory"
    run([sys.executable, "-B", str(source / "tools/collectives/sst/stage.py"),
         str(source), revision, str(source_lock)], log, 90, stdout=subprocess.DEVNULL)
    run([sys.executable, "-B", str(source / "tools/collectives/memory_sst/memory_sst.py"),
         "stage", "--revision", revision, "--output", str(memory_lock)],
        log, 90, stdout=subprocess.DEVNULL)
    run(["tar", "-C", str(payload_root), "-xf", str(memory_lock / "source.tar")],
        log, 90, stdout=subprocess.DEVNULL)
    # Archive the submodules from their locked Git objects as well.
    for name in ("spdlog", "picojson"):
        module = source / "3rdparty" / name
        pointer = git(source, "rev-parse", revision + ":3rdparty/" + name)
        if git(module, "rev-parse", "HEAD") != pointer:
            raise ValueError("Submodule revision mismatch")
        archive = workspace / f"{name}.tar"
        run(["git", "-C", str(module), "archive", "-o", str(archive), pointer],
            log, 90, stdout=subprocess.DEVNULL)
        target = payload_root / "source" / "3rdparty" / name
        target.mkdir(parents=True, exist_ok=True)
        run(["tar", "-C", str(target), "-xf", str(archive)], log, 90, stdout=subprocess.DEVNULL)
    return payload_root


def remote(script, log, timeout, stdin=None):
    return subprocess.check_output([*SSH, script], stdin=stdin, stderr=log, timeout=timeout)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    options = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    revision = options["revision"]
    phase = options["phase"]
    if not re.fullmatch(r"[a-f0-9]{40}", revision) or phase not in ("memory", "urma-build"):
        parser.error("Provide a full TileXR commit and a supported phase")
    os.environ["GIT_TERMINAL_PROMPT"] = "0"
    os.environ["GCM_INTERACTIVE"] = "never"
    os.environ["GIT_CONFIG_COUNT"] = "1"
    os.environ["GIT_CONFIG_KEY_0"] = "core.autocrlf"
    os.environ["GIT_CONFIG_VALUE_0"] = "false"
    os.environ["MSYS2_ARG_CONV_EXCL"] = "*"
    workspace = Path(tempfile.mkdtemp(prefix=f"tilexr-sst-{phase}-", dir=Path.cwd())).resolve()
    log = workspace / "driver.log"
    bind = ""
    stage_name = "source_stage"
    try:
        payload_root = stage(revision, workspace, log)
        stage_name = "remote_image_and_transfer"
        with log.open("ab") as remote_errors:
            command = ("set -e; "
                       f"test \"$(docker image inspect --format '{{{{.Id}}}} {{{{.Architecture}}}}' {IMAGE})\" = "
                       f"'{IMAGE} arm64'; mktemp -d /opt/tilexr-unified-{phase}.XXXXXXXX")
            bind = remote(command, remote_errors, 45).decode().strip()
            if not re.fullmatch(r"/opt/tilexr-unified-[a-z-]+\.[A-Za-z0-9]+", bind):
                raise ValueError("Unexpected bind path")
            archive = workspace / "payload.tar"
            run(["tar", "-C", str(payload_root), "-cf", str(archive),
                 "source", "source-lock", "memory/source-lock.json"], log, 120, stdout=subprocess.DEVNULL)
            with archive.open("rb") as payload:
                remote("tar -xf - -C " + shlex.quote(bind), remote_errors, 420, stdin=payload)
            stage_name = phase
            with (SCRIPT_DIR / "unified_host.sh").open("rb") as host_script:
                result = remote(shlex.join(["bash", "-s", "--", bind, IMAGE, phase, revision]),
                                remote_errors, 23000 if phase == "memory" else 4500, stdin=host_script)
        receipt = json.loads(result)
        if receipt["revision"] != revision or receipt["phase"] != phase:
            raise ValueError("Remote receipt identity mismatch")
        receipt["bind"] = bind
        print(json.dumps(receipt, ensure_ascii=True))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        if isinstance(error, subprocess.CalledProcessError):
            reason = f"exit={error.returncode}"
        else:
            reason = type(error).__name__
        print(f"{stage_name} failed ({reason}) bind={bind or 'not_created'}", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
