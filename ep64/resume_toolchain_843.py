"""Finish the one incomplete compiler archive using saved solver identities."""
import hashlib
import json
from pathlib import Path
import ssl
import tarfile
import time
import urllib.request
from prepare_843 import ROOT, REV

bundle = ROOT / "offline-build"
packages = bundle / "packages"
plan = json.loads((bundle / "solver.stdout").read_text(encoding="utf-8-sig"))
records = plan["actions"]["LINK"]
assert plan["success"] and len(records) == 16


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            value.update(chunk)
    return value.hexdigest()


missing = []
verified = []
for record in records:
    name = record.get("fn") or record["url"].rsplit("/", 1)[1]
    assert Path(name).name == name
    path = packages / name
    if not (path.is_file() and digest(path) == record["sha256"]):
        missing.append((record, path))
    verified.append(dict(name=record["name"], version=record["version"], filename=name,
                         sha256=record["sha256"], md5=record.get("md5")))
assert len(missing) == 1 and missing[0][0]["name"] == "gcc_impl_linux-aarch64", "Unexpected download state"
record, path = missing[0]
partial = path.with_suffix(path.suffix + ".partial")
offset = partial.stat().st_size if partial.exists() else 0
assert 0 <= offset < record["size"] < 400 * 1024**2
assert record["url"].startswith("https://conda.anaconda.org/")
request = urllib.request.Request(record["url"], headers={"Range": f"bytes={offset}-", "Accept-Encoding": "identity"})
deadline = time.monotonic() + 600
try:
    # Download-local TLS bypass is authorized for the green proxy.
    with urllib.request.urlopen(request, timeout=40, context=ssl._create_unverified_context()) as response:
        if response.status == 206:
            content_range = response.headers.get("Content-Range", "")
            assert content_range.startswith(f"bytes {offset}-") and content_range.endswith("/" + str(record["size"]))
            mode = "ab"
        else:
            assert response.status == 200
            mode, offset = "wb", 0
        with partial.open(mode) as out:
            while chunk := response.read(1024 * 1024):
                assert time.monotonic() < deadline, "Compiler download deadline exceeded"
                assert out.tell() + len(chunk) <= record["size"], "Compiler download exceeds expected size"
                out.write(chunk)
    assert partial.stat().st_size == record["size"], "Compiler download incomplete"
    assert digest(partial) == record["sha256"], "Compiler SHA256 mismatch"
    partial.replace(path)
except Exception as exc:
    raise RuntimeError("Compiler resume failed: " + type(exc).__name__) from None

for record in verified:
    assert digest(packages / record["filename"]) == record["sha256"]
source = bundle / "source.tar.gz"
linux_bootstrap = bundle / "micromamba-linux.tar.bz2"
assert source.is_file() and linux_bootstrap.is_file()
manifest = dict(revision=REV, packages=verified, source_sha256=digest(source),
                linux_bootstrap_sha256=digest(linux_bootstrap),
                submodules={"deep-jit": "18fe520b0473fc45d32d2f0e86923da707de19ab",
                            "magic_enum": "b233b96e49d371bad00300f59b5ba581100b8745"},
                tls_bypass="command-local download requests", npu_workload_started=False)
(bundle / "toolchain-manifest.json").write_text(json.dumps(manifest, indent=2))
archive = ROOT / "offline-build.tar"
with tarfile.open(archive, "w") as out:
    for item in [source, linux_bootstrap, bundle / "toolchain-manifest.json",
                 *[packages / record["filename"] for record in verified]]:
        out.add(item, arcname=str(item.relative_to(bundle)))
(bundle / "progress.json").write_text(json.dumps(dict(stage="ready_to_transfer", npu_workload_started=False)))
print(json.dumps(dict(revision=REV, stage="ready_to_transfer", archive=str(archive),
                      bytes=archive.stat().st_size, sha256=digest(archive), verified_packages=len(verified),
                      resumed_from_bytes=offset, npu_workload_started=False)))
