"""Package preserved SST suites and verify their prepared inputs on the simulator host."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

from pack_switch_logs_remote import DOCS, sha256


OPT = Path("/opt")
IMAGE = "sha256:19e063d4eebab9785ad24b175ee1567dfb24c1180698f67fe0ab32a731a19cd5"
DOC_ARCHIVE = OPT / "tilexr-alltoall-sst-handoff-20261130T034209Z-kjodn80x/alltoall-sst-switch-logs.zip"
MEMORY = "memory_direct_schedule_no_gate"
GROUPS = (
    ("split-write-0", "lr8-sim-split0.Kzvj0um0", ("8p-suite", "16p-suite")),
    ("split-write-1", "lr8-sim-split1.P9yM1g9z", ("8p-suite", "16p-suite")),
    ("queue-state-0", "lr8-queue-sim-native-queue.TneszQLD", ("8p-suite", "16p-suite")),
    ("queue-state-1-cq-0", "lr8-queue-sim-split1.KF6UgMwQ", ("8p-suite", "16p-suite")),
    ("cq-1", "lr8-queue-sim-cq-gm.5ENLExDw", ("8p-suite", "16p-suite")),
    ("sq-fetch-0", "clos-sq-fetch0.5W2qwZRv", ("16p-suite",)),
    ("sq-fetch-1", "clos-sq-fetch1.VJpqizCK", ("16p-suite",)),
    ("sdma-disabled-loader", "sdma-copy0.GoSPzk4t", ("8p-suite",)),
    ("mte-copy", "sdma-copy1.AKhUJUQ1", ("8p-suite",)),
    ("jetty-32-writers", "yYVl0HCC", ("jetty_peers-suite",)),
    ("jetty-2-writers", "lwyOBZxB", ("jetty_peers-suite",)),
    ("jetty-ub-diagnostic", "wfLDGzhx", ("jetty_peers-suite",)),
    ("memory-first-failure", "candidate.1NtrtEvh", (f"suites/{MEMORY}",)),
    ("memory-baseline-retry", "baseline.evizhkny", (f"suites/{MEMORY}",)),
    ("memory-candidate-retry", "candidate.WCBuP2VU", (f"suites/{MEMORY}",)),
)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def check_preflight(root, suites):
    commands = 'set -e\nfor suite in "$@"; do python3 -B "$suite/case_tools.py" preflight; done'
    args = ["docker", "run", "--rm", "--network", "none", "--runtime=ascend",
            "--mount", f"type=bind,src={root},dst=/work,readonly", IMAGE,
            "bash", "-c", commands, "preflight", *("/work/" + suite for suite in suites)]
    try:
        result = subprocess.run(args, capture_output=True, timeout=180)
        return result.returncode, result.stdout + result.stderr
    except subprocess.TimeoutExpired as error:
        return 124, (error.stdout or b"") + (error.stderr or b"")


def inventory(group):
    label, suffix, suites = group
    memory = label.startswith("memory-")
    prefix = "tilexr-urma-unitest." if label.startswith("jetty-") else "tilexr-sst-08f501a0-"
    root = OPT / (prefix + suffix)
    selected = set()
    cases = []
    for name in suites:
        suite = root / name
        manifest = read(suite / ("prepared.json" if memory else "manifest.json"))
        hashes = manifest["files"]
        bad = []
        for relative, expected in hashes.items():
            path = suite / relative
            if not path.is_file() or sha256(path) != expected:
                bad.append(relative)
        selected.add(suite)
        if memory:
            selected.update((root / f"{MEMORY}.json", root / f"results/{MEMORY}", root / "source-lock.json"))
            binary = suite / "kernel.o"
            logs = list((root / f"results/{MEMORY}").glob("run/sst.log"))
            status = root / f"results/{MEMORY}/run/process.json"
            threads, timeout = 64, 900
        else:
            snapshot = read(suite / "environment.snapshot.json")
            configured = Path(snapshot["settings"]["config_file"])
            selected.add(root / configured.relative_to("/work").parent)
            for pattern in ("*qualified", "*qualified-abi"):
                selected.update(root.glob(pattern))
            binary, = sorted((suite / "kernel").glob("*.o"))
            logs = sorted(suite.glob("runs/*/sim.log"))
            status = suite / "execution.json"
            record = read(status)
            threads, timeout = record.get("threads"), record.get("simulation_timeout")
        if not binary.is_file() or not logs:
            raise ValueError(f"Missing object or log in {suite}")
        artifact_sha = sha256(binary)
        expected_sha = manifest["kernel"]["sha256"] if memory else read(
            suite / "production_provenance.json")["kernel_sha256"]
        if artifact_sha != expected_sha:
            bad.append(str(binary.relative_to(suite)))
        cases.append({
            "suite": name, "threads": threads, "simulation_timeout": timeout,
            "object": str(binary.relative_to(root)), "object_sha256": artifact_sha,
            "input_file_count": len(hashes), "input_mismatches": bad,
            "yaml_count": sum(p.is_file() and p.suffix in {".yml", ".yaml"} for p in suite.rglob("*")),
            "bin_files": sum(p.is_file() for p in (suite / "bin").rglob("*")),
            "dump_files": sum(p.is_file() for p in (suite / "dumps").rglob("*")),
            "output_files": sum(p.is_file() for p in (suite / "OUTPUT").rglob("*")),
            "sim_logs": [str(path.relative_to(root)) for path in logs],
            "execution_receipt": str(status.relative_to(root)),
        })
    selected.add(root / "receipts")
    files = set()
    for path in selected:
        if path.is_file():
            files.add(path)
        elif path.is_dir():
            files.update(item for item in path.rglob("*") if item.is_file())
    if any(not path.resolve().is_relative_to(root) for path in files):
        raise ValueError(f"File resolves outside the retained bind: {root}")
    code, log = (None, b"Memory prepared.json and deployed ELF checked.") if memory else check_preflight(root, suites)
    row = {"name": label, "bind": str(root), "preflight_exit": code, "cases": cases}
    return row, sorted(files), log


def main():
    with ThreadPoolExecutor(max_workers=3) as pool:
        groups = list(pool.map(inventory, GROUPS))
    folder = Path(tempfile.mkdtemp(prefix="tilexr-alltoall-sst-replay-", dir=OPT))
    output = folder / "alltoall-sst-replay.zip"
    partial = output.with_suffix(".partial")
    rows = [row for row, _, _ in groups]
    try:
        with ZipFile(DOC_ARCHIVE) as original, ZipFile(partial, "w", ZIP_DEFLATED, compresslevel=3) as archive:
            for name in DOCS:
                archive.writestr(name, original.read(name))
            archive.write(Path(__file__).with_name("sst-replay-readme.md"), "README.md")
            archive.writestr("replay-cases.json", json.dumps({"image": IMAGE, "groups": rows}, indent=2) + "\n")
            for row, files, log in groups:
                root = Path(row["bind"])
                archive.writestr(f"preflight/{row['name']}.log", log)
                for path in files:
                    archive.write(path, f"cases/{row['name']}/{path.relative_to(root)}")
        with ZipFile(partial) as archive:
            if archive.testzip() is not None:
                raise ValueError("ZIP integrity check failed")
            entries = len(archive.namelist())
        checksum = sha256(partial)
        size = partial.stat().st_size
        os.replace(partial, output)
        output.chmod(0o600)
        output.with_suffix(".zip.sha256").write_text(f"{checksum}  {output.name}\n", encoding="ascii")
    finally:
        partial.unlink(missing_ok=True)
    report = {"archive": str(output), "sha256": checksum, "bytes": size, "entries": entries,
              "groups": len(rows), "suites": sum(len(row["cases"]) for row in rows),
              "preflight_failed": [row["name"] for row in rows if row["preflight_exit"] not in (0, None)],
              "mismatches": [[row["name"], case["suite"], len(case["input_mismatches"])]
                             for row in rows for case in row["cases"] if case["input_mismatches"]],
              "without_bin": [[row["name"], case["suite"]] for row in rows for case in row["cases"]
                              if not row["name"].startswith("memory-") and case["bin_files"] == 0]}
    print(json.dumps(report, separators=(",", ":")))


if __name__ == "__main__":
    main()
