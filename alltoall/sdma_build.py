"""Build two pinned LR8 objects on the green SST host with one macro changed."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import re
import shlex
import subprocess
import tempfile

from lr8 import IMAGE, RESULTS, REVISION, SSH


ARCHIVE = RESULTS / "alltoall-sst-sdma-prep-gju1lnoz/source.tar.gz"
ARCHIVE_SHA256 = "c6879226561208a66346a5226a2cf2f1d6367e6c2d18c39cb6cfa5b8bc889d2a"
MACRO = "-DTILEXR_ALLTOALL_A5_SIM_MTE_COPY="


def build(workspace, payload, builder, value):
    state = {"mte_copy": value}

    def remote(stage, args, timeout, data=None):
        state["stage"] = stage
        result = subprocess.run([*SSH, shlex.join(args)], input=data, capture_output=True, timeout=timeout)
        (workspace / f"{value}-{stage}.log").write_bytes(result.stdout + result.stderr)
        state["exit"] = result.returncode
        if result.returncode:
            state["ssh_denied"] = b"permission denied" in result.stderr.lower()
            raise ValueError(stage)
        return result.stdout.decode("utf-8").strip()

    name = None
    try:
        prefix = f"/opt/tilexr-sst-08f501a0-sdma-copy{value}."
        bind = remote("bind", ["mktemp", "-d", prefix + "XXXXXXXX"], 25)
        assert re.fullmatch(re.escape(prefix) + "[a-zA-Z0-9]{8}", bind)
        name = Path(bind).name
        state["bind"] = bind
        remote("upload", ["tar", "-xzf", "-", "-C", bind], 105, payload)
        options = ["docker", "run", "--rm", "-i", "--name", name, "--network", "none", "--runtime=ascend",
                   "--mount", f"type=bind,src={bind},dst=/work", IMAGE, "bash", "-s", "--", str(value)]
        record = json.loads(remote("build", options, 350, builder))
        (workspace / f"{value}-build.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
        state.update(stage="built", sha256=record["sha256"])
        return state, record
    except (ValueError, OSError, AssertionError, subprocess.SubprocessError) as error:
        state["error"] = type(error).__name__
        if name and state["stage"] == "build":
            try:
                subprocess.run([*SSH, "docker rm -f " + shlex.quote(name)], capture_output=True, timeout=20)
                command = ["tail", "-n", "60", bind + "/receipts/build.log", bind + "/receipts/configure.log"]
                result = subprocess.run([*SSH, shlex.join(command)], capture_output=True, timeout=20)
                (workspace / f"{value}-failure.log").write_bytes(result.stdout + result.stderr)
                markers = ("error:", "undefined symbol", "no such file", "not supported", "invalid")
                state["diagnostics"] = [marker for marker in markers if marker.encode() in result.stdout.lower()]
            except (OSError, subprocess.SubprocessError) as readback_error:
                state["readback_error"] = type(readback_error).__name__
        return state, None


def main():
    payload = ARCHIVE.read_bytes()
    assert hashlib.sha256(payload).hexdigest() == ARCHIVE_SHA256
    builder = Path(__file__).with_name("sdma_build_remote.sh").read_bytes()
    workspace = Path(tempfile.mkdtemp(prefix="alltoall-sst-sdma-build-", dir=RESULTS))
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = [pool.submit(build, workspace, payload, builder, value) for value in (0, 1)]
        sides = [job.result() for job in pending]
    result = {"workspace": str(workspace), "revision": REVISION, "image": IMAGE,
              "sides": [state for state, _ in sides]}
    if all(receipt for _, receipt in sides):
        off, on = [receipt for _, receipt in sides]
        result["only_mte_copy_changed"] = [MACRO + "1" if arg == MACRO + "0" else arg
                                           for arg in off["compile"]] == on["compile"]
        result["same_link"] = off["link"] == on["link"]
        result["same_environment"] = all(off[key] == on[key] for key in ("compiler", "environment"))
    (workspace / "handoff.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, separators=(",", ":")))


if __name__ == "__main__":
    main()
