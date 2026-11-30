"""Run the LR8 MTE control and the disabled-SDMA loader negative control."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shlex
import subprocess
import tempfile

from lr8 import ENV, IMAGE, RESULTS, REVISION, SSH, UBUS, REPO, RunFailed, git_output, qualify, run, run_case


TARGET = REPO.with_name("alltoall-sst-08f501a0-sdma-loader-controls")
VARIANT = "sim-sdma-disabled-loader"
CASES = (
    (0, VARIANT, "/opt/tilexr-sst-08f501a0-sdma-copy0.GoSPzk4t",
     "89f8b9c50c2018a81b09dd1e4df9af0e02d981142cf9271a5ed7f52db6716399"),
    (1, "sim-split1", "/opt/tilexr-sst-08f501a0-sdma-copy1.AKhUJUQ1",
     "bacf628e1b1e5e0c82f4a3cf797b3998c83f3ae3899237b20204b88807d96e6f"),
)


def prepare_tools(work):
    assert not TARGET.exists()
    run(["git", "worktree", "add", "--detach", str(TARGET), REVISION], REPO, work / "worktree.log", 60)
    patches = {
        "cli.py": ('choices=("sim-split0", "sim-split1"))',
                   f'choices=("sim-split0", "sim-split1", "{VARIANT}"))'),
        "qualification.py": ("MTE_COPY=1, MTE_QUEUE_STATE=1,",
                             f'MTE_COPY=int(config["sim_variant"] != "{VARIANT}"), MTE_QUEUE_STATE=1,'),
    }
    files = []
    for name, (old, new) in patches.items():
        path = TARGET / "tools/collectives/sst" / name
        body = path.read_bytes()
        assert body.count(old.encode()) == 1
        path.write_bytes(body.replace(old.encode(), new.encode()))
        files.append(str(path.relative_to(TARGET)))
    run(["git", "add", "--", *files], TARGET, work / "git-add.log", 20)
    run(["git", "-c", "user.name=Codex", "-c", "user.email=codex@openai.com", "commit", "-m",
         "Recognize the LR8 SDMA disabled-loader diagnostic variant"], TARGET, work / "git-commit.log", 25)
    assert not git_output(["status", "--porcelain"], TARGET).strip()
    return git_output(["rev-parse", "HEAD"], TARGET).decode().strip()


def compare_side(work, tools_head, case):
    value, variant, bind, expected_sha = case
    stage = work / str(value)
    stage.mkdir()
    state = {"mte_copy": value, "bind": bind, "tool_commit": tools_head}
    source = str(Path("/work/build/src/collectives/sst/tilexr_alltoall_urma_lr8_kernel.o")).replace("\\", "/")
    name = Path(bind).name + "-8p"
    container = None

    def remote(label, args, timeout=40, data=None):
        state["stage"] = label
        return run([*SSH, shlex.join(args)], stage, stage / (label + ".log"), timeout, data)

    try:
        container = remote("container", ["docker", "run", "-dt", "--name", name, "--network", "none",
                           "--runtime=ascend", "--ipc=shareable", "--shm-size=64m", "--ulimit", "nofile=524288:524288",
                           "--mount", f"type=bind,src={bind},dst=/work", IMAGE, "bash", "-l"])
        assert remote("image", ["docker", "inspect", "--format", "{{.Id}} {{.Image}}", name]) == f"{container} {IMAGE}"
        hashes = remote("fingerprints", ["docker", "exec", container, "sha256sum", "/work/source-lock/SOURCE_LOCK.json",
                                        ENV, UBUS, source]).splitlines()
        source_lock, cann, ubus, obj = (line.split()[0] for line in hashes)
        assert obj == expected_sha
        hostname = remote("hostname", ["hostname", "-s"])
        state["stage"] = "qualify"
        prepared, config = qualify(stage, variant, name, container, hostname, (source_lock, cann, ubus), 8,
                                   repo=TARGET, revision=REVISION, diagnostics={}, simulation_timeout=180)
        options = json.loads(config.read_text(encoding="utf-8"))
        options["tool_commit"] = tools_head
        config.write_text(json.dumps(options), encoding="utf-8")
        state["stage"] = "unitest"
        state["controller"] = run_case(prepared, config, 8, repo=TARGET)
        reader = Path(__file__).with_name("sdma_loader_status.py").read_bytes()
        output = remote("status", ["docker", "exec", "-i", container, "python3", "-B", "-"], 55, reader)
        state["sst"] = json.loads(output)
        state["stage"] = "finished"
    except (ValueError, OSError, AssertionError, RunFailed, subprocess.SubprocessError) as error:
        state["error"] = type(error).__name__
        if isinstance(error, RunFailed):
            state["error_stage"], state["exit"] = error.args
    finally:
        if container:
            phase = state["stage"]
            try:
                state["removed"] = remote("cleanup", ["docker", "rm", "-f", container], 45) == container
            except (RunFailed, OSError, subprocess.SubprocessError):
                state["removed"] = False
            state["stage"] = phase
    return state


def main():
    work = Path(tempfile.mkdtemp(prefix="alltoall-sst-sdma-loader-", dir=RESULTS))
    tools_head = prepare_tools(work)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda case: compare_side(work, tools_head, case), CASES))
    summary = {"logs": str(work), "sides": results}
    (work / "handoff.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, separators=(",", ":")))


if __name__ == "__main__":
    main()
