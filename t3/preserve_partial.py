"""Save the cancelled T3 run's validated samples on the green workstation."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile

from run_source_first import SSH


parser = argparse.ArgumentParser()
parser.add_argument("--args-file", type=Path, required=True)
args = json.loads(parser.parse_args().args_file.read_text())
host, run = args["host"], args["run"]
if not re.fullmatch(r"public_fp8(?:_[12])?", host) or not re.fullmatch(r"tilexr-t3-[0-9a-f-]+", run):
    raise ValueError("invalid SSH alias or run")
directory = Path(os.environ["LOCALAPPDATA"]) / "CrossZone" / "tilexr" / run
directory.mkdir(parents=True, exist_ok=True)
program = Path(__file__).with_name("collect_partial_remote.py").read_bytes()
with (directory / "partial-collection.log").open("ab") as diagnostics:
    proc = subprocess.run(SSH + [host, f"python3 - {run}"], input=program, stdout=subprocess.PIPE,
                          stderr=diagnostics, check=True, timeout=60)
sha, data = proc.stdout.split(b"\n", 1)
digest = hashlib.sha256(data).hexdigest()
if sha.decode("ascii") != digest:
    raise ValueError("archive checksum mismatch")
with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
    if set(archive.getnames()) != {"rank-times.csv", "summary.json", "manifest.json", "routes.bin"}:
        raise ValueError("unexpected archive members")
    summary = json.load(archive.extractfile("summary.json"))
    fixture = archive.extractfile("routes.bin").read()
    if hashlib.sha256(fixture).hexdigest() != summary["routes_sha256"]:
        raise ValueError("downloaded route checksum mismatch")
name = "completed-t3-measurements.tar.gz"
temporary = directory / (name + ".part")
temporary.write_bytes(data)
if hashlib.sha256(temporary.read_bytes()).hexdigest() != digest:
    raise ValueError("saved archive checksum mismatch")
temporary.replace(directory / name)
summary["archive"] = {"file": name, "bytes": len(data), "sha256": digest}
print(json.dumps(summary, separators=(",", ":")))
