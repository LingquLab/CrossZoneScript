"""Create a self-contained set of fixed-input cases and their operator evidence."""

import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

from minidemo_check import observe
from minidemo_remote import ARCHIVE, IMAGE_ID, write_json

PROBLEMS = {
    "queue-state": ("queue-state-0", "queue-state-1-cq-0"),
    "jetty-writers": ("jetty-32-writers", "jetty-2-writers", "jetty-ub-diagnostic"),
    "sdma-prewarm": ("sdma-disabled-loader", "mte-copy"),
    "udma-stripe": ("split-write-0", "split-write-1"),
    "sq-fetch": ("sq-fetch-0", "sq-fetch-1"),
    "cq-doorbell": ("queue-state-1-cq-0", "cq-1"),
    "memory-no-gate": ("memory-first-failure", "memory-baseline-retry", "memory-candidate-retry"),
}
SCRIPTS = Path(__file__).parent
IMAGE = "sha256:" + IMAGE_ID


def digest(path):
    sha = hashlib.sha256()
    with path.open("rb") as fp:
        for chunk in iter(lambda: fp.read(1024 * 1024), b""):
            sha.update(chunk)
    return sha.hexdigest()


def package_probe(root, specification):
    source = Path(specification["bind"])
    result = json.loads((source / "probe-result.json").read_text())
    expected_timeout = specification.get("timeout")
    if expected_timeout:
        if "timed out after" not in result.get("error", "") or (source / "case/sim.log").stat().st_size == 0:
            raise ValueError(f"No timeout evidence in {source.name}")
    elif result.get("exit") != 0:
        raise ValueError(f"Probe did not exit cleanly: {source.name}")
    name = result["name"]
    case = root / "cases" / specification["problem"] / "demo" / name
    shutil.copytree(source / "case", case, ignore=shutil.ignore_patterns(".run.lock", ".execution.lock"))
    for name in ("compile.json", "compile.log", "link.log", "minidemo_aicore.cpp", "probe-result.json"):
        shutil.copyfile(source / name, case / name)
    shutil.copyfile(SCRIPTS / "minidemo_check.py", case / "check.py")
    expected = {"kind": specification["kind"], "observed": specification.get("observed"),
                "correct_behavior": specification["correct_behavior"]}
    if expected_timeout:
        expected["timeout"] = expected_timeout
    actual = None if expected_timeout else observe(case, expected)
    if actual != expected["observed"]:
        raise ValueError(f"Stored dump disagrees with expected observation in {case.name}: {actual}")
    if digest(case / "probe.o") != result["object_sha256"]:
        raise ValueError(f"Stored device object changed in {case.name}")
    write_json(case / "expected.json", expected)
    (case / "run.sh").write_text(
        "#!/usr/bin/env bash\nset -eo pipefail\ncd /work/case\n"
        "source /opt/sim/cann-env.sh\nsource /opt/sim/sst-env.sh\n"
        "mkdir -p replay\nshopt -s nullglob\n"
        "for output in bin OUTPUT dumps; do\n"
        "  if [[ -e $output ]]; then mv -- \"$output\" \"replay/${output}.$(date +%s%N)\"; fi\n"
        "done\n"
        f"rc=0\ntimeout --kill-after=10s {expected_timeout or 130}s sst -n 8 ./test_UBusSim.py > replay/sim.log 2>&1 || rc=$?\n"
        "printf '%s\\n' \"$rc\" > replay/exit-code\n"
        "python3 check.py\n",
        encoding="utf-8",
    )
    (case / "run.sh").chmod(0o755)
    return dict(result, observed=actual, path=case.relative_to(root).as_posix(),
                status=specification["status"])


def collect_replays(root):
    replays = {}
    desired = set(group for groups in PROBLEMS.values() for group in groups)
    for work in sorted(Path("/opt").glob("tilexr-sst-switch-*")):
        path = work / "handoff.json"
        if not path.is_file():
            continue
        result = json.loads(path.read_text())
        group = result["group"]
        if group not in desired or result.get("stage") != "finished" or result.get("sst_exit") == 1:
            continue
        if group in replays and path.stat().st_mtime <= replays[group][0].stat().st_mtime:
            continue
        replays[group] = (path, result)
    with ZipFile(ARCHIVE) as archive:
        old = json.loads(archive.read("replay-cases.json"))
        groups = {group["name"]: group["cases"] for group in old["groups"]}
        for name in sorted(desired):
            if name not in groups:
                continue
            # Reuse original device and fixture identities. Store the fresh run in a sibling.
            destination = root / "operator-runs" / name
            prefix = f"cases/{name}/"
            for member in archive.infolist():
                if not member.is_dir() and member.filename.startswith(prefix):
                    relative = member.filename.removeprefix(prefix)
                    target = destination / "original" / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(member) as source, target.open("wb") as output:
                        shutil.copyfileobj(source, output)
            if name in replays:
                path, result = replays[name]
                replay = destination / "ubsim2-v3100"
                shutil.copytree(path.parent, replay)
                groups[name] = {"original": groups[name], "fresh": result}
            else:
                groups[name] = {"original": groups[name]}
    return {name: groups[name] for name in sorted(desired & groups.keys())}


def main():
    request = json.loads(Path(sys.argv[1]).read_text())
    output = Path(tempfile.mkdtemp(prefix="tilexr-alltoall-minidemos-", dir="/opt"))
    root = output / "alltoall-sst-minidemos"
    root.mkdir()
    probes = [package_probe(root, item) for item in request["probes"]]
    groups = collect_replays(root)
    write_json(root / "cases.json", {"image": IMAGE, "requested_log_levels": {"UBusSim": 2, "V310": 0},
                                    "problems": PROBLEMS, "demos": probes, "operator_runs": groups})
    shutil.copyfile(SCRIPTS / "minidemo_README.md", root / "README.md")
    shutil.copyfile(SCRIPTS / "sst_green_image.py", root / "sst_green_image.py")
    files = sorted(path for path in root.rglob("*") if path.is_file())
    (root / "SHA256SUMS").write_text("".join(
        f"{digest(path)}  {path.relative_to(root).as_posix()}\n" for path in files), encoding="utf-8")
    file = output / "alltoall-sst-minidemos.zip"
    with ZipFile(file, "w", compression=ZIP_DEFLATED, compresslevel=3) as archive:
        for path in [*files, root / "SHA256SUMS"]:
            archive.write(path, path.relative_to(output))
    with ZipFile(file) as archive:
        if archive.testzip() is not None:
            raise ValueError("ZIP integrity validation failed")
    print(json.dumps({"archive": str(file), "bytes": file.stat().st_size, "sha256": digest(file),
                      "demos": len(probes), "operator_groups": sorted(groups), "files": len(files) + 1},
                     separators=(",", ":")))


if __name__ == "__main__":
    main()
