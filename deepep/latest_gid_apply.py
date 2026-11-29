"""Apply the previously verified local GID correction to the newly installed JIT headers."""
import hashlib
import json
import pathlib
import re
import subprocess

from remote_prepare import BASE, SHA


def main():
    # Select the explicitly authorized host address from local IP ownership.
    result = subprocess.run(["ip", "-j", "address", "show"], capture_output=True, text=True, timeout=10, check=True)
    addresses = {address.get("local") for link in json.loads(result.stdout) for address in link.get("addr_info", [])}
    hosts = addresses & {"90.90.93.83", "90.90.93.86"}
    assert len(hosts) == 1, "cannot uniquely establish the host's GID mapping"
    host = hosts.pop()
    gid = 2 if host == "90.90.93.83" else 1
    record = BASE / "gid-fix.json"
    assert not record.exists(), "GID correction already recorded; inspect before repeating"
    package = BASE / ".venv/lib/python3.11/site-packages/deep_ep"
    header = package / "_kernel_src/shmem/src/device/gm2gm/engine/rdma_backends/rdma_device_backend_hns_1825.hpp"
    original = header.read_bytes()
    before = hashlib.sha256(original).hexdigest()
    assert before == "35db8880dceafb941dcd9671bdea1167dc926c9f37de150998619ca6ade9e263"
    pattern = r"constexpr uint32_t ACLSHMEMI_HNS_1825_SQ_DB_SGID_IDX = 1;"
    text = original.decode()
    assert len(re.findall(pattern, text)) == 1
    (BASE / "original-hns-header.backup").write_bytes(original)
    header.write_text(re.sub(pattern, "constexpr uint32_t ACLSHMEMI_HNS_1825_SQ_DB_SGID_IDX = " + str(gid) + ";", text))
    cache = BASE / ("jit-cache-gid" + str(gid))
    assert not cache.exists(), "new per-host JIT namespace required"
    metadata = json.loads((package / "_build_info.json").read_text())
    for name, expected in metadata["shmem_runtime"].items():
        assert hashlib.sha256((package / ".libs" / name).read_bytes()).hexdigest() == expected
    wheel = json.loads((BASE / "wheel-result.json").read_text())
    assert wheel["revision"] == SHA
    report = {
        "prepared": True, "base_revision": SHA, "gid_index": gid,
        "package": str(package), "jit_header": str(header), "original_header_sha256": before,
        "effective_header_sha256": hashlib.sha256(header.read_bytes()).hexdigest(),
        "jit_cache": str(cache), "base_wheel_sha256": wheel["wheel_sha256"],
        "local_change": "SHMEM device SQ doorbell GID constexpr only", "shared_libraries_unchanged": True,
    }
    record.write_text(json.dumps(report))
    print(json.dumps(report), flush=True)


if __name__ == "__main__":
    main()
