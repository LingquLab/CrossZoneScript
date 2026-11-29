"""Prepare task-owned Linux checkouts and venv; never run a device kernel."""
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys

BASE = pathlib.Path("/root/cross-zone/f64d4494-df67-4390-94f1-cee9a1436f69")
SHA = "43c24267634dd577247396298ff64306a173e843"
REPO = BASE / "DeepEP"
INPUTS = BASE / "inputs" / ("DeepEP-test-" + SHA[:12])


def run(argv, stage, timeout, cwd=BASE):
    with (BASE / (stage + ".stdout")).open("wb") as out, (BASE / (stage + ".stderr")).open("wb") as err:
        subprocess.run([str(value) for value in argv], cwd=cwd, stdout=out, stderr=err, timeout=timeout, check=True)


def head(directory):
    return subprocess.check_output(["git", "-C", str(directory), "rev-parse", "HEAD"], text=True).strip()


def main():
    assert head(REPO) == SHA
    manifest = json.loads((INPUTS / "inputs.json").read_text())
    assert manifest["revision"] == SHA
    for relative, expected in manifest["files"].items():
        source = INPUTS / relative
        digest = hashlib.sha256()
        with source.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        assert digest.hexdigest() == expected, "SCP input checksum mismatch: " + relative
    for name, expected in manifest["dependencies"].items():
        dest = REPO / "third-party" / name
        if not (dest / ".git").exists():
            assert not dest.exists() or not list(dest.iterdir()), "nonempty dependency destination"
            run(["git", "clone", "--no-checkout", INPUTS / (name + ".bundle"), dest], "clone-" + name, 60)
            run(["git", "checkout", "--detach", expected], "checkout-" + name, 30, dest)
        assert head(dest) == expected
    header = REPO / "third-party/shmem/3rdparty/json/single_include/nlohmann/json.hpp"
    header.parent.mkdir(parents=True, exist_ok=True)
    if header.exists():
        assert hashlib.sha256(header.read_bytes()).hexdigest() == manifest["files"]["json.hpp"]
    else:
        shutil.copy2(INPUTS / "json.hpp", header)
    venv = BASE / ".venv"
    if not venv.exists():
        run([sys.executable, "-m", "venv", "--system-site-packages", venv], "create-venv", 60)
    python = venv / "bin/python"
    run([python, "-m", "pip", "install", "--no-index", "--find-links", INPUTS / "wheelhouse", "-r", REPO / "requirements-build.txt"], "install-build-requirements", 120)
    code = "import json,torch,torch_npu; print(json.dumps({'torch':str(torch.__version__),'torch_npu':str(torch_npu.__version__),'npu_count':torch.npu.device_count()}))"
    environment = json.loads(subprocess.check_output([str(python), "-c", code], cwd=BASE, text=True, timeout=40))
    assert environment["torch"] == "2.11.0+cpu" and environment["torch_npu"] == "2.11.0.post2" and environment["npu_count"] == 16
    print(json.dumps({"prepared": True, "revision": SHA, "python": str(python), "dependencies": manifest["dependencies"], "environment": environment}), flush=True)


if __name__ == "__main__":
    main()
