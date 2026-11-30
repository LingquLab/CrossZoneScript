"""Measure Gateway reduce with 40 active reducer cores in the two pinned builds."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import tarfile
import tempfile

from run import SSH, StageFailure, bundle, checked

REVISION = "57848da6ff1f2e6e1b7034ce9ba8fd0d7020abe1"
ROOT = '"$HOME/.cache/tilexr-ht-be110cc8"'
CAMPAIGN = "gateway40-57848da6ff1f"
CHUNKS = (256, 512, 1024, 2048, 4096)

WORKER = r"""
from pathlib import Path
import shutil
import subprocess
import sys

source, run, binary, mode, timeout = sys.argv[1:]
source, run = Path(source), Path(run)
launcher = run / ("launcher-" + mode)
launcher.mkdir()
scripts = source / "tests/moonep_combine_ht"
harness = (scripts / "bench_send.py").read_text()
choices = '"reduce": (8, 16, 24, 32)'
assert harness.count(choices) == 1
harness = harness.replace(choices, '"reduce": (8, 16, 24, 32, 40)')
if mode == "on":
    point = "            if args.routes:\n"
    assert harness.count(point) == 1
    harness = harness.replace(point, '            cmd += ["--profile", str(output / "tilexr")]\n' + point)
(launcher / "bench_send.py").write_text(harness)
shutil.copyfile(scripts / "bench_gateway_reduce.py", launcher / "bench_gateway_reduce.py")
subprocess.run([
    sys.executable, "-u", str(launcher / "bench_gateway_reduce.py"),
    "--binary", binary, "--output", str(run / mode), "--cores", "40",
    "--dispatch-ep", "64", "--combine-ep", "8", "--msprof", shutil.which("msprof"),
    "--idle-timeout", timeout,
], check=True)
"""

REMOTE = r"""
set -eo pipefail
export LC_ALL=C
umask 077
revision=$1
campaign=$2
idle_timeout=$3
archive_digest=$4
root="$HOME/.cache/tilexr-ht-be110cc8"
source_dir="$root/src-$revision"
previous="$root/profile-${revision:0:12}"
output="$root/$campaign"
if [[ ! -f "$source_dir/CMakeLists.txt" ]]; then
    archive="$root/tilexr-$revision.tar.gz"
    printf '%s  %s\n' "$archive_digest" "$archive" | sha256sum -c
    mkdir -p "$source_dir"
    tar -xzf "$archive" -C "$source_dir"
fi
cd "$source_dir"
source /usr/local/Ascend/cann/set_env.sh >"$output/environment.log" 2>&1
source scripts/common_env.sh >>"$output/environment.log" 2>&1
unset ASCEND_RT_VISIBLE_DEVICES

for mode in off on; do
    flag=${mode^^}
    build="$previous/build-$flag"
    binary="$build/src/moonep/combine_ht/tilexr_combine_ht_test"
    cache="$build/CMakeCache.txt"
    if ! [[ -x "$binary" ]] ||
       ! grep -qFx "TILEXR_ENABLE_PROFILING:BOOL=$flag" "$cache" ||
       ! grep -qFx "TILEXR_COMBINE_HT_SIM_SEND:BOOL=OFF" "$cache" ||
       ! grep -qFx "CMAKE_HOME_DIRECTORY:INTERNAL=$source_dir" "$cache"; then
        build="$output/build-$flag"
        binary="$build/src/moonep/combine_ht/tilexr_combine_ht_test"
        if cmake -S . -B "$build" -DCMAKE_BUILD_TYPE=Release -DTILEXR_BUILD_COMBINE_HT=ON \
            -DTILEXR_COMBINE_HT_SIM_SEND=OFF -DTILEXR_BUILD_UNITEST=OFF \
            -DTILEXR_ENABLE_PROFILING="$flag" -DBUILD_TESTING=ON >"$output/build-$mode.log" 2>&1 &&
            timeout 600 cmake --build "$build" --target tilexr_combine_ht_test -j8 >>"$output/build-$mode.log" 2>&1 &&
            ctest --test-dir "$build" -R '^tilexr_combine_ht_contract$' --output-on-failure >>"$output/build-$mode.log" 2>&1; then
            printf 'build_%s=pass\n' "$mode"
        else
            printf 'build_%s=fail\n' "$mode"
            continue
        fi
    else
        printf 'build_%s=reused\n' "$mode"
    fi
    rc=0
    python3 -u "$output/worker.py" "$source_dir" "$output" "$binary" "$mode" "$idle_timeout" \
        >"$output/$mode.log" 2>&1 || rc=$?
    printf 'mode=%s rc=%s\n' "$mode" "$rc"
    if (( rc )); then
        awk '/^(waiting|completed) mode=reduce / || /failed ranks|kernel tasks under|devices still busy|No space left/ {print}' \
            "$output/$mode.log" | tail -6
    fi
done
"""


def fetch_source(ssh):
    check = subprocess.run(ssh + [f"test -f {ROOT}/src-{REVISION}/CMakeLists.txt"], timeout=30)
    if check.returncode == 0:
        return "reuse"
    args = argparse.Namespace(revision=REVISION, ref="refs/heads/codex/combine-ht-multi-jetty")
    with tempfile.TemporaryDirectory() as scratch:
        archive = bundle(args, Path(scratch))
        sha = hashlib.sha256()
        with archive.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                sha.update(block)
            stream.seek(0)
            checked("upload_source", ssh + [f"umask 077 && cat > {ROOT}/tilexr-{REVISION}.tar.gz"],
                    stdin=stream, timeout=240)
    return sha.hexdigest()


def download(ssh, mode, local):
    final = local / f"{mode}.tar.gz"
    pending = final.with_suffix(".gz.part")
    with pending.open("wb") as stream:
        result = subprocess.run(
            ssh + [f"tar -czf - -C {ROOT}/{CAMPAIGN}/{mode} report.json rank-times.csv"],
            timeout=120, stdout=stream, stderr=subprocess.PIPE,
        )
    if result.returncode:
        print(json.dumps({"stage": "download", "mode": mode, "exit": result.returncode}))
        return
    with tarfile.open(pending) as archive:
        report = json.load(archive.extractfile("report.json"))
        assert sum(1 for _ in archive.extractfile("rank-times.csv")) == 6401
        assert report["mode"] == "reduce" and report["rounds"] == 20 and report["warmup"] == 5
        assert [(row["chunk"], row["cores"]) for row in report["cases"]] == [(chunk, 40) for chunk in CHUNKS]
    pending.replace(final)
    digest = hashlib.sha256(final.read_bytes()).hexdigest()
    print(json.dumps({"mode": mode, "revision": REVISION, "samples": 6400,
                      "cases": report["cases"], "green_archive": str(final), "sha256": digest}))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    config = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    os.environ["GIT_TERMINAL_PROMPT"] = "0"
    ssh = SSH + [config["host"]]
    checked("prepare", ssh + [f"umask 077 && mkdir {ROOT}/{CAMPAIGN}"], timeout=30)
    source_digest = fetch_source(ssh)
    checked("upload_worker", ssh + [f"umask 077 && cat > {ROOT}/{CAMPAIGN}/worker.py"],
            input=WORKER.encode(), timeout=30)
    command = "bash -s -- " + shlex.join((REVISION, CAMPAIGN, str(config["idle_timeout"]), source_digest))
    proc = subprocess.run(ssh + [command], input=REMOTE.encode(), capture_output=True, timeout=config["timeout"])
    lines = proc.stdout.decode("utf-8", errors="replace").splitlines()
    print(json.dumps({"stage": "remote_finished", "exit": proc.returncode, "stderr_bytes": len(proc.stderr)}))
    for line in lines:
        if line.startswith(("build_", "mode=", "waiting ", "completed ")):
            print(line)
    local = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "CrossZone" / "tilexr" / CAMPAIGN
    local.mkdir(parents=True, exist_ok=True)
    for mode in ("off", "on"):
        if f"mode={mode} rc=0" in lines:
            download(ssh, mode, local)


if __name__ == "__main__":
    try:
        main()
    except StageFailure:
        pass
    except subprocess.TimeoutExpired:
        print(json.dumps({"stage": "gateway40_deadline_expired"}))
