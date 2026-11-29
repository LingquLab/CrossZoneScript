"""Install the recorded candidate wheel in a new venv and fix its JIT header only."""
import argparse
import hashlib
import json
import pathlib
import re
import subprocess
import sys

ORIGINAL = pathlib.Path("/root/cross-zone/f64d4494-df67-4390-94f1-cee9a1436f69")
BASE = ORIGINAL / "gid-corrected-43c2426"
SHA = "43c24267634dd577247396298ff64306a173e843"
HEADER = "_kernel_src/shmem/src/device/gm2gm/engine/rdma_backends/rdma_device_backend_hns_1825.hpp"
ORIGINAL_HEADER_HASH = "35db8880dceafb941dcd9671bdea1167dc926c9f37de150998619ca6ade9e263"


def digest(path):
    with pathlib.Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def step(args, name, timeout):
    with (BASE / (name + ".stdout")).open("wb") as out, (BASE / (name + ".stderr")).open("wb") as err:
        subprocess.run([str(arg) for arg in args], cwd=BASE, stdout=out, stderr=err, timeout=timeout, check=True)


def main(gid):
    assert gid in (1, 2)
    BASE.mkdir(exist_ok=True, parents=True)
    record = BASE / "gid-fix.json"
    assert not record.exists(), "GID preparation already recorded; inspect before repeating"
    provenance = json.loads((ORIGINAL / "wheel-result.json").read_text())
    assert provenance["revision"] == SHA
    wheel = pathlib.Path(provenance["wheel"])
    assert wheel.parent == ORIGINAL / "wheels"
    assert digest(wheel) == provenance["wheel_sha256"] == "6a04902ab4437937f864ef0ba4ab15ab0f88e1efc914a7766e7c82dd140304ca"
    venv = BASE / ".venv"
    if venv.exists():
        previous = BASE / "install-gid-wheel.stdout"
        assert previous.is_file() and "already installed" in previous.read_text(), "unexpected existing venv; inspect previous effects"
        assert not (venv / "lib/python3.11/site-packages/deep_ep").exists(), "local package already installed; inspect before repeating"
    else:
        step([sys.executable, "-m", "venv", "--system-site-packages", venv], "create-gid-venv", 60)
    python = venv / "bin/python"
    step([python, "-m", "pip", "install", "--no-index", "--no-deps", "--ignore-installed", wheel], "install-gid-wheel", 120)
    package = venv / "lib/python3.11/site-packages/deep_ep"
    metadata = json.loads((package / "_build_info.json").read_text())
    assert metadata["source_sha256"] == "6f6e821c0e5624fe9955c1163da5b9523a69fac5ba547c3b3b42742767376558"
    header = package / HEADER
    assert digest(header) == ORIGINAL_HEADER_HASH
    original = header.read_bytes()
    text = original.decode("utf-8")
    pattern = r"constexpr uint32_t ACLSHMEMI_HNS_1825_SQ_DB_SGID_IDX = 1;"
    assert len(re.findall(pattern, text)) == 1
    changed = re.sub(pattern, "constexpr uint32_t ACLSHMEMI_HNS_1825_SQ_DB_SGID_IDX = " + str(gid) + ";", text)
    assert changed.count("sq_db.bs.sgid_index = ACLSHMEMI_HNS_1825_SQ_DB_SGID_IDX;") == 1
    (BASE / "original-hns-header.backup").write_bytes(original)
    header.write_text(changed, encoding="utf-8")
    # Preserve all SDK/build manifests. The explicit local-change receipt describes the JIT override.
    for name, expected in metadata["shmem_runtime"].items():
        assert digest(package / ".libs" / name) == expected
    cache = BASE / ("jit-cache-gid" + str(gid))
    assert not cache.exists(), "fresh JIT namespace required for the changed device header"
    helper = BASE / "ops/remote_prepare.py"
    helper.write_text(
        "import pathlib,subprocess\n"
        + "BASE=pathlib.Path(" + repr(str(BASE)) + ")\n"
        + "REPO=pathlib.Path(" + repr(str(ORIGINAL / "DeepEP")) + ")\n"
        + "SHA=" + repr(SHA) + "\n"
        + "def head(directory):\n    return subprocess.check_output(['git','-C',str(directory),'rev-parse','HEAD'],text=True,timeout=15).strip()\n",
        encoding="utf-8",
    )
    report = {
        "prepared": True, "base_revision": SHA, "gid_index": gid,
        "package": str(package), "jit_header": str(header),
        "original_header_sha256": ORIGINAL_HEADER_HASH, "effective_header_sha256": digest(header),
        "jit_cache": str(cache), "base_wheel_sha256": provenance["wheel_sha256"],
        "local_change": "SHMEM device SQ doorbell GID constexpr only", "shared_libraries_unchanged": True,
        "original_installation_unchanged": True,
    }
    record.write_text(json.dumps(report), encoding="utf-8")
    print(json.dumps(report), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--gid", type=int, required=True)
    main(parser.parse_args().gid)
