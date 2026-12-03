"""Stage a pinned EP16 revision and benchmark the requested profile mode on .188."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import shlex
import tempfile

import benchmark
import build

DEFAULT_HOST = "90.90.93.188"
TEST_HOSTS = {DEFAULT_HOST, "90.90.93.79"}
TOOLKIT = "/usr/local/Ascend/cann-9.2.T101/set_env.sh"
RUNTIME = "/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79/runtime-install"
CLOCK_ROOT = PurePosixPath(RUNTIME).parent
BUILD = r'''
set -eo pipefail
root=$1
runtime=$2
toolkit=$3
revision=$4
digest=$5
clock_root=${6:-}
exec 3>&1 >"$root/build.log" 2>&1
phase=setup
trap 'code=$?; printf "%s %s\n" "$phase" "$code" > "$root/build-status.txt"; exit "$code"' EXIT
source "$toolkit"
printf '%s  %s\n' "$digest" "$root/source.tar.gz" | sha256sum --check --status
python3 - "$root/source.tar.gz" "$revision" <<'PY'
import sys
import tarfile
with tarfile.open(sys.argv[1], 'r:gz') as archive:
    assert archive.pax_headers['comment'] == sys.argv[2]
PY
mkdir -p "$root/source"
tar -xzf "$root/source.tar.gz" -C "$root/source"
release="$root/source/dispatch/dispatch-release"
phase=runtime-verify
python3 - "$release/third_party/TileXR/include" "$runtime/include" <<'PY'
from pathlib import Path
import sys

vendor, installed = map(Path, sys.argv[1:])
for name in ('tilexr_api.h', 'comm_args.h', 'tilexr_rdma.h', 'tilexr_sdma_types.h',
             'tilexr_rdma_device_types.h', 'tilexr_udma_fullmesh.h'):
    expected = (vendor / name).read_bytes().replace(b'\r\n', b'\n')
    actual = (installed / name).read_bytes().replace(b'\r\n', b'\n')
    assert expected == actual, name
PY
clock_args=()
if [[ -n "$clock_root" ]]; then
    phase=clock-verify
    test -s "$clock_root/clock-source/.ubx-clock-revision"
    test -s "$clock_root/clock-install/include/tilexr_straggler.h"
    clock_args=(-DUBX_BUILD_CLOCK_CALIBRATOR=ON
        "-DUBX_CLOCK_TILEXR_SOURCE=$clock_root/clock-source"
        "-DUBX_CLOCK_TILEXR_INSTALL=$clock_root/clock-install")
fi
phase=build
cmake -S "$release" -B "$root/dispatch-build" -DCMAKE_BUILD_TYPE=Release \
    -DUBX_EP_SIZE=16 -DUBX_BUILD_HARDWARE_TESTS=ON -DTILEXR_INSTALL="$runtime" "${clock_args[@]}"
cmake --build "$root/dispatch-build" -j8
phase=fixture
python3 "$release/testcase/generate_cases.py" --mode ep16 --output "$root/fixtures"
phase=complete
printf '%s\n' "$revision" > "$root/build-revision"
printf '{"built":true}\n' >&3
'''
RUN = r'''
root = Path(sys.argv[1])
destination = root / sys.argv[2]
bs = int(sys.argv[3])
revision = sys.argv[4]
profile_mode = sys.argv[5]
cleanup_reduce_launcher = sys.argv[6] == '1'
assert (root / 'build-revision').read_text().strip() == revision
assert not destination.exists(), "prior execution directory exists"
ROOT, OUTPUT = root, destination

def port_range():
    for port in range(14000, 49000, 100):
        try:
            for offset in range(61):
                with socket.socket() as probe:
                    probe.bind(('0.0.0.0', port+offset))
        except OSError:
            continue
        return port
    raise RuntimeError('No free coordination port range')

def process_info(pid):
    try:
        stat = (Path('/proc') / str(pid) / 'stat').read_text()
        name, fields = stat.rsplit(') ', 1)
        columns = fields.split()
        return name.split('(', 1)[1], int(columns[1]), columns[19]
    except (FileNotFoundError, ProcessLookupError):
        return None


def reduce_launchers(occupant_pids):
    launchers = {}
    for pid in occupant_pids:
        info = process_info(pid)
        if not info or info[0] != 'reduce_test' or info[1] <= 1:
            continue
        parent = info[1]
        identity = process_info(parent)
        if identity and identity[0] == 'hydra_pmi_proxy':
            launchers[parent] = identity
    return launchers


def release_reduce_launchers(occupant_pids):
    count = 0
    for pid, identity in reduce_launchers(occupant_pids).items():
        try:
            threads = (Path('/proc') / str(pid) / 'task').iterdir()
            children = {int(child) for thread in threads
                        for child in (thread / 'children').read_text().split()}
        except (FileNotFoundError, ProcessLookupError):
            continue
        workers = {child:process_info(child) for child in children}
        if not children & occupant_pids or any(
            not worker or worker[:2] != ('reduce_test', pid) for worker in workers.values()
        ):
            continue
        if process_info(pid) != identity:
            continue
        try:
            os.kill(pid, signal.SIGTERM)
            count += 1
        except ProcessLookupError:
            pass
    return count


port = port_range()
counts = dict(term_sent=0, kill_sent=0, launcher_term_sent=0)
for _ in range(8):
    pids = occupants()
    if not pids:
        break
    if cleanup_reduce_launcher:
        launcher_count = release_reduce_launchers(pids)
        counts['launcher_term_sent'] += launcher_count
    for key, count in clear_occupants(pids, follow_original_pids=True).items():
        counts[key] += count
remaining = occupants()
(root / f'{destination.name}-npu-cleanup.json').write_text(json.dumps(counts))
assert not remaining, f'NPU occupied after preflight ({len(remaining)} processes)'
release = root / 'source/dispatch/dispatch-release'
command = [sys.executable, str(release/'tests/hardware/run_dispatch_ep16.py'),
           '--build', str(root/'dispatch-build'), '--case-dir', str(root/'fixtures/ep16'),
           '--output', str(destination), '--port', str(port), '--bs', str(bs),
           '--profile-mode', profile_mode, '--warmup', '10', '--measured', '50']
with (root / f'{destination.name}-controller.log').open('w') as log:
    result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=380)
if result.returncode:
    raise RuntimeError(f'BS{bs} worker controller exited {result.returncode}')
summary = json.loads((destination / 'summary.json').read_text())
assert summary['passed'] and summary['ep_size'] == 16 and summary['bs'] == bs
full = profile_mode == 'full'
assert summary['profile_mode'] == profile_mode and summary['stage_details_enabled'] == full
assert (summary['event_count'] > 0) if full else (summary['event_count'] == 0)
assert summary['warmup'] == 10 and summary['measured'] == 50
summary.update(revision=revision, cleanup=counts, remote_results=str(destination))
print(json.dumps(summary, separators=(',', ':')))
'''


def prepare(host, root, revision, clock_root=None, extra_sources=(), runtime=RUNTIME):
    remote = f"if test -f {root}/build-revision; then cat {root}/build-revision; fi"
    installed = benchmark.ssh(host, remote).decode().strip()
    if installed:
        assert installed == revision
        if clock_root:
            benchmark.ssh(host, f"test -x {root}/dispatch-build/ubx_clock_calibrate && "
                                f"test -s {root}/dispatch-build/ubx_clock_wait.o", stage="verify EP16 clock build")
        return
    with tempfile.TemporaryDirectory(prefix="ubx-ep16-source-", dir=Path.cwd()) as temporary:
        work = Path(temporary).resolve()
        repository = work / "tilexr"
        build.pin(repository, build.TILEXR, [revision])
        archive = build.archive(work, repository, "source", revision, "dispatch/dispatch-release", *extra_sources)
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        benchmark.ssh(host, f"mkdir -p {root}")
        build.remote(host, build.SSH.with_name("scp.exe"), str(archive),
                     f"root@{host}:{root}/source.tar.gz", timeout=300)
        arguments = ["bash", "-s", "--", str(root), str(runtime), TOOLKIT, revision, digest]
        if clock_root:
            arguments.append(str(clock_root))
        command = shlex.join(arguments)
        receipt = json.loads(benchmark.ssh(host, command, payload=BUILD.encode(), timeout=1200, stage="EP16 build"))
        assert receipt["built"]


def run(args):
    host = args.get("host", DEFAULT_HOST)
    assert host in TEST_HOSTS
    revision = args["revision"]
    assert len(revision) == 40 and int(revision, 16) >= 0
    profile_mode = args.get("profile_mode", "full")
    assert profile_mode in ("full", "core-total")
    root = PurePosixPath(f"/root/ubx-ep16-full-{revision[:7]}")
    output = Path(args["destination"])
    assert output.is_absolute()
    output.mkdir(parents=True, exist_ok=True)
    prepare(host, root, revision)
    path = Path(__file__).with_name("run_remote.py")
    helpers = path.read_text(encoding="utf-8").split("def preflight(", 1)[0]
    selected = args.get("batch_sizes", [32, 64, 128])
    assert selected and set(selected) <= {32, 64, 128, 256}
    retry = int(args.get("retry", 0))
    cleanup_reduce_launcher = "1" if args.get("cleanup_reduce_launcher") else "0"
    cases = {}
    for bs in selected:
        saved = output / f"bs{bs}.json"
        if saved.is_file():
            summary = json.loads(saved.read_text(encoding="utf-8"))
            assert (summary["revision"], summary["profile_mode"], summary.get("host", DEFAULT_HOST)) == (
                revision, profile_mode, host)
        else:
            name = f"bs{bs}-{profile_mode}"
            if retry:
                name += f"-retry{retry}"
            python = shlex.join(["python3", "-", str(root), name, str(bs), revision,
                                 profile_mode, cleanup_reduce_launcher])
            library = shlex.quote(f"{RUNTIME}/lib:{RUNTIME}/lib64:{root}/dispatch-build")
            shell = f"source {shlex.quote(TOOLKIT)} >/dev/null && export LD_LIBRARY_PATH={library}:\"${{LD_LIBRARY_PATH:-}}\" && exec {python}"
            command = shlex.join(["bash", "-lc", shell])
            result = benchmark.ssh(host, command, payload=(helpers + RUN).encode(),
                                   timeout=680, stage=f"EP16 BS{bs} {profile_mode}")
            summary = dict(json.loads(result), host=host)
            temporary = saved.with_suffix(".tmp")
            temporary.write_text(json.dumps(summary, indent=2), encoding="utf-8")
            temporary.replace(saved)
        cases[bs] = [round(summary[key], 3) for key in
                     ("core_mean_us", "rank_mean_us", "round_rank_max_mean_us", "round_rank_max_p95_us")]
        cases[bs] += [summary["event_count"], summary["cleanup"]]
    return dict(revision=revision, host=host, ep_size=16, profile_mode=profile_mode, clock_aligned=False,
                          warmup=10, measured=50,
                          columns=["core_mean_us", "rank_mean_us", "round_rank_max_mean_us",
                                   "round_rank_max_p95_us", "event_count", "cleanup"],
                          cases=cases, green_results=str(output))



def main(args):
    modes = args.get("profile_modes")
    if modes is None:
        result = run(args)
    else:
        assert sorted(modes) == ["core-total", "full"]
        output = Path(args["destination"])
        cases = {mode: run(dict(args, profile_mode=mode, destination=str(output / mode)))
                 for mode in modes}
        for bs in args["batch_sizes"]:
            hashes = {json.loads((output / mode / f"bs{bs}.json").read_text(encoding="utf-8"))["route_sha256"]
                      for mode in modes}
            assert len(hashes) == 1, f"BS{bs} route fixture mismatch between profile modes"
        result = dict(revision=args["revision"], host=args.get("host", DEFAULT_HOST), profile_modes=cases)
    print(json.dumps(result, separators=(",", ":")))

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    main(json.loads(parser.parse_args().args_file.read_text(encoding="utf-8")))
