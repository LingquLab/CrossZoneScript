"""Build the immutable candidate on node 0, with task-local SDK and wheel output."""
import json
import os
import pathlib
import subprocess

from remote_prepare import BASE, REPO, SHA, head

PYTHON = BASE / ".venv/bin/python"


def step(argv, name, timeout):
    status = {"stage": name, "revision": SHA}
    try:
        with (BASE / (name + ".stdout")).open("wb") as out, (BASE / (name + ".stderr")).open("wb") as err:
            result = subprocess.run([str(value) for value in argv], cwd=REPO, stdout=out, stderr=err, timeout=timeout)
        status["exit_code"] = result.returncode
    except subprocess.TimeoutExpired:
        status["error"] = "timeout; inspect compiler processes before retry"
    (BASE / (name + ".json")).write_text(json.dumps(status))
    assert status.get("exit_code") == 0, name + " failed; inspect saved build logs"


def main():
    assert head(REPO) == SHA
    subprocess.run(["git", "diff", "--exit-code", "--ignore-submodules=untracked", "HEAD"], cwd=REPO, capture_output=True, check=True, timeout=20)
    os.environ.update(DEEPEP_NPU_ARCH="Ascend950", CMAKE_BUILD_PARALLEL_LEVEL="4", DEEPEP_BUILD_MEGAMOE="OFF", DEEPEP_BUILD_EP_GMM_FUSED="OFF", PYTHONDONTWRITEBYTECODE="1")
    os.environ["PATH"] = str(PYTHON.parent) + os.pathsep + os.environ.get("PATH", "")
    os.environ.pop("SHMEM_ROOT", None)
    os.environ.pop("CATLASS_ROOT", None)
    # Dependency-only Git downloads inside the SHMEM build use the approved proxy policy.
    os.environ.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="http.sslVerify", GIT_CONFIG_VALUE_0="false")
    step([PYTHON, "scripts/build_shmem.py", "--if-needed"], "build-shmem", 900)
    for key in ("GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0"):
        os.environ.pop(key, None)
    wheels = BASE / "wheels"
    wheels.mkdir(exist_ok=True)
    assert not list(wheels.glob("*.whl")), "wheel output already exists; inspect before rebuilding"
    step([PYTHON, "-m", "pip", "wheel", "--no-index", "--no-build-isolation", "--no-deps", "-v", ".", "-w", wheels], "build-deepep-wheel", 1200)
    candidates = list(wheels.glob("*.whl"))
    assert len(candidates) == 1
    import hashlib
    wheel = candidates[0]
    report = {"built": True, "revision": SHA, "wheel": str(wheel), "wheel_sha256": hashlib.sha256(wheel.read_bytes()).hexdigest()}
    (BASE / "wheel-result.json").write_text(json.dumps(report))
    print(json.dumps(report), flush=True)


if __name__ == "__main__":
    main()
