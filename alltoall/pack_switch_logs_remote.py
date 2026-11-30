"""Archive the AllToAll switch handoff and its retained SST logs on the server."""

from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile


HANDOFF = "sst-switch-instruction-logs.md"
DOCS = (
    HANDOFF, "sst-experiment-receipts.md", "sst-reproduction.md", "sst-switch-inventory.md",
    "sst-regression-cases.tsv", "green-environment-check.md", "memory-status-cleanup.patch",
)
LEGACY = {
    "tilexr-urma-unitest.yYVl0HCC": "32-writer-lane",
    "tilexr-urma-unitest.lwyOBZxB": "2-writer-lane",
    "tilexr-urma-unitest.wfLDGzhx": "UB-diagnostic",
}
TRACE_SUFFIXES = {".log", ".txt", ".trace", ".dump", ".csv", ".jsonl"}


def sha256(path):
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(2**20), b""):
            digest.update(block)
        return digest.hexdigest()


def regular(path, base):
    return path.is_file() and path.resolve() == path and path.is_relative_to(base)


def collect(base, handoff):
    import re

    paths = set(re.findall(r"/opt/(tilexr-sst-08f501a0-[A-Za-z0-9_.-]+/[0-9]+p-suite/runs/[A-Za-z0-9.]+/sim\.log)", handoff))
    if len(paths) != 14:
        raise ValueError("Expected 14 distinct simulator log references in the handoff")
    primary = [base / path for path in sorted(paths)]
    for root in LEGACY:
        suite = base / root / "jetty_peers-suite"
        primary.extend(sorted(suite.glob("runs/*/sim.log")))
    missing = [str(path) for path in primary if not regular(path, base)]
    for root in list(LEGACY)[:2]:
        if not any(path.is_relative_to(base / root) and regular(path, base) for path in primary):
            missing.append(str(base / root / "jetty_peers-suite/runs/*/sim.log"))
    files = set(primary)
    for log in primary:
        suite = log.parents[2]
        bind = suite.parent
        files.update((log.with_name("run.json"), log.with_name("pid.json")))
        for name in ("execution.json", "runner.log", "scenario.json", "production_provenance.json",
                     "library_load_expectations.json", "library_load_observations.json",
                     "queue_end_state.json", "sdma-loader-status.json"):
            files.add(suite / name)
        files.update(log for log in (bind / "receipts").glob("*.log"))
        files.add(bind / "receipts/sdma-build.json")
        files.update(bind.glob("*qualified/cmake-artifact.json"))
        if "clos-sq-fetch" in bind.name:
            for directory in ("OUTPUT", "dumps"):
                files.update(path for path in (suite / directory).rglob("*")
                             if path.suffix.lower() in TRACE_SUFFIXES)
    diagnostic = base / "tilexr-urma-unitest.wfLDGzhx"
    for relative in ("OUTPUT", "dumps", "bin"):
        files.update(path for path in diagnostic.glob(f"*suite/{relative}/**/*")
                     if path.suffix.lower() in TRACE_SUFFIXES or "wqe" in path.name.lower())
    files.update(diagnostic.glob("*qualified/cmake-artifact.json"))
    return sorted(path for path in files if regular(path, base)), primary, missing


def pack(base, target, docs):
    files, primary, missing = collect(base, docs[HANDOFF].decode("utf-8"))
    payload_bytes = sum(path.stat().st_size for path in files)
    if shutil.disk_usage(target).free < payload_bytes + 64 * 1024**2:
        raise OSError("Insufficient free space for archive")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    folder = Path(tempfile.mkdtemp(prefix=f"tilexr-alltoall-sst-handoff-{stamp}-", dir=target))
    folder.chmod(0o700)
    output = folder / "alltoall-sst-switch-logs.zip"
    temporary = output.with_suffix(".partial")
    log_entries = ["logs/" + path.relative_to(base).as_posix() for path in files]
    manifest = {
        "archive_created_utc": stamp,
        "host_log_root": str(base),
        "documents": sorted(docs),
        "logs": [{"member": member, "host_path": str(path), "bytes": path.stat().st_size}
                 for path, member in zip(files, log_entries)],
        "missing_sim_logs": missing,
    }
    try:
        with ZipFile(temporary, "w", compression=ZIP_DEFLATED, compresslevel=3, allowZip64=True) as archive:
            for name, body in docs.items():
                archive.writestr(name, body)
            for path, member in zip(files, log_entries):
                archive.write(path, member)
            archive.writestr("manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
        with ZipFile(temporary) as archive:
            if archive.testzip() is not None or set(archive.namelist()) != {*docs, *log_entries, "manifest.json"}:
                raise ValueError("Archive verification failed")
            if archive.read(HANDOFF) != docs[HANDOFF]:
                raise ValueError("Handoff differs from the staged copy")
        digest = sha256(temporary)
        temporary.chmod(0o600)
        os.replace(temporary, output)
        digest_file = folder / (output.name + ".sha256")
        digest_file.write_text(f"{digest}  {output.name}\n", encoding="ascii")
        digest_file.chmod(0o600)
    finally:
        temporary.unlink(missing_ok=True)
    return {
        "state": "verified" if not missing else "verified_with_missing_logs",
        "archive": str(output), "sha256": digest, "archive_bytes": output.stat().st_size,
        "documents": len(docs), "log_files": len(files), "sim_logs": sum(path in files for path in primary),
        "missing_sim_logs": missing,
    }


def main():
    if len(sys.argv) == 2:
        with ZipFile(sys.argv[1]) as source:
            docs = {name: source.read(name) for name in DOCS}
    else:
        with ZipFile(io.BytesIO(sys.stdin.buffer.read())) as source:
            docs = {name: source.read(name) for name in DOCS}
    print(json.dumps(pack(Path("/opt"), Path("/opt"), docs), separators=(",", ":")))


if __name__ == "__main__":
    main()
