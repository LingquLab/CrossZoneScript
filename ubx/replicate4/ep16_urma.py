"""Run synchronized four-card EP16 URMA or MEM measurements on .188."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shlex
import sys
import tempfile

import benchmark
import build
import ep16_performance

GROUPS = {"within_4p": (0, 1, 2, 3), "same_zone_across_4p": (0, 4, 8, 12)}
COUNTS = (1, 4, 8, 16, 32, 64, 128, 256, 512)

RUN = r'''
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import signal
import shutil
import socket
import subprocess
import sys
import time

root, revision, clock, mode, phase, attempt, runtime_revision, backend, runtime = sys.argv[1:]
root = Path(root)
assert (root / "build-revision").read_text().strip() == revision
out = root / f"{backend}-{phase}-{mode}-{attempt}"
assert not out.exists(), "prior execution directory exists"
devices = (0, 1, 2, 3) if mode == "within_4p" else (0, 4, 8, 12)
counts = (16,) if phase == "smoke" else (
    (8, 16, 32) if phase == "confirm" else (1, 4, 8, 16, 32, 64, 128, 256, 512))

def pick_rootinfo():
    generated = root / "hccl_rootinfo.json"
    for path in (Path("/etc/hccl_rootinfo.json"), Path("/etc/hccl_rootinfo.json.bak"), generated):
        if path.is_file() and path.stat().st_size:
            return path
    tool = shutil.which("mindcluster-tools")
    if tool is None:
        raise RuntimeError("no HCCL RootInfo file or installed mindcluster-tools")
    log = root / "rootinfo-generator.log"
    with log.open("w") as output:
        result = subprocess.run([tool, "rootinfo", "--output", str(generated)],
                                stdout=output, stderr=subprocess.STDOUT, timeout=90)
    if result.returncode or not generated.is_file() or not generated.stat().st_size:
        raise RuntimeError(f"RootInfo generation failed with exit status {result.returncode}")
    return generated

def values_with_key(node, key):
    if isinstance(node, dict):
        if key in node:
            yield node
        for child in node.values():
            yield from values_with_key(child, key)
    elif isinstance(node, list):
        for child in node:
            yield from values_with_key(child, key)

def drop_non_udma_addresses(node):
    if isinstance(node, dict):
        for child in node.values():
            drop_non_udma_addresses(child)
    elif isinstance(node, list):
        node[:] = [child for child in node if not (
            isinstance(child, dict) and isinstance(child.get("addr"), str)
            and len(child["addr"]) == 12)]
        for child in node:
            drop_non_udma_addresses(child)

def rootinfo_for_routes(path):
    info = json.loads(path.read_text())
    drop_non_udma_addresses(info)
    ranks = {int(rank["device_id"]): rank for rank in values_with_key(info, "device_id")}
    for rank in ranks.values():
        eids = list(values_with_key(rank, "addr"))
        if not eids or any(not re.fullmatch(r"[0-9A-Fa-f]{32}", entry["addr"]) for entry in eids):
            raise RuntimeError(f"invalid remaining EID entries for device {rank['device_id']}")
        single_ports = [entry["ports"][0] for entry in eids if len(entry["ports"]) == 1]
        assert len(single_ports) == len(set(single_ports)), "ambiguous single-port EIDs"
        if mode == "within_4p":
            for entry in eids:
                if len(entry["ports"]) > 1:
                    entry["ports"] = [port for port in entry["ports"] if port not in single_ports]
        else:
            aggregate, = [entry for entry in eids if len(entry["ports"]) == 4]
            for entry in eids:
                if len(entry["ports"]) == 1 and entry["ports"][0] in aggregate["ports"]:
                    entry["ports"] = []
    topo_path = Path(next(values_with_key(info, "topo_file_path"))["topo_file_path"])
    routes = {}
    for edge in values_with_key(json.loads(topo_path.read_text()), "local_a"):
        if not all(edge.get(field) for field in ("local_a_ports", "local_b_ports")):
            continue
        a, b = int(edge["local_a"]), int(edge["local_b"])
        routes.setdefault((a, b), edge["local_a_ports"][0])
        routes.setdefault((b, a), edge["local_b_ports"][0])
    local = {device: int(ranks[device]["local_id"]) for device in devices}
    for src in devices:
        ports = [port for eid in values_with_key(ranks[src], "addr") for port in eid["ports"]]
        for dst in devices:
            if dst == src:
                continue
            route = routes.get((local[src], local[dst]))
            if mode == "within_4p" and ports.count(route) != 1:
                raise RuntimeError(f"RootInfo has no unique direct UDMA route for {src}->{dst}")
            if mode == "same_zone_across_4p" and route is not None:
                raise RuntimeError(f"unexpected direct link for UB_SW4 test {src}->{dst}")
    destination = root / f"{out.name}-rootinfo.json"
    destination.write_text(json.dumps(info))
    return destination

rootinfo = None
if backend == "urma":
    rootinfo = rootinfo_for_routes(pick_rootinfo())
    os.environ["TILEXR_UDMA_ROOTINFO_PATH"] = str(rootinfo)
    if mode == "same_zone_across_4p":
        os.environ["UBX_EP16_URMA_QP_ROUTE"] = "port_count:4"
else:
    baseline = Path("/root/ubx-ep16-first-hop-cad038c")
    assert (baseline / "build-revision").read_text().strip() == "cad038cb84ebe1ea8fb64390a4693f7a09376a0b"
    baseline_results = json.loads((baseline / f"exchange36-{mode}-1/summary.json").read_text())[mode]
    assert set(map(str, counts)) <= baseline_results.keys()
    links = []
    for build_root in (baseline, root):
        worker = build_root / "dispatch-build/ubx_ep16_first_hop"
        loaded = subprocess.check_output(["ldd", str(worker)], text=True, timeout=10)
        library, = re.findall(r"libtile-comm\.so\s*=>\s*(\S+)", loaded)
        links.append(Path(library).resolve())
    assert links[0] == links[1] and Path(runtime).resolve() in links[0].parents
    driver = Path("/usr/local/Ascend/driver/version.info")
    driver_version = None
    if driver.is_file():
        match = re.search(r"^Version\s*=\s*([\w.-]+)", driver.read_text(), re.MULTILINE)
        if match:
            driver_version = match[1]

def occupying():
    with ThreadPoolExecutor(max_workers=len(devices)) as pool:
        return set().union(*pool.map(device_occupants, devices))

def identity(pid):
    try:
        fields = (Path("/proc") / str(pid) / "stat").read_text().rsplit(") ", 1)[1].split()
        return fields[19]
    except (FileNotFoundError, ProcessLookupError):
        return None

cleanup = {"term_sent": 0, "kill_sent": 0}
terminated = set()
for _ in range(10):
    occupied = occupying()
    if not occupied:
        break
    assert all(pid > 1 and pid not in (os.getpid(), os.getppid()) for pid in occupied)
    for pid in sorted(occupied):
        start_time = identity(pid)
        if start_time is None:
            continue
        process = (pid, start_time)
        sig, label = (signal.SIGKILL, "kill_sent") if process in terminated else (signal.SIGTERM, "term_sent")
        if identity(pid) != start_time:
            continue
        try:
            os.kill(pid, sig)
            cleanup[label] += 1
            terminated.add(process)
        except ProcessLookupError:
            pass
    time.sleep(4)
remaining = occupying()
cleanup["remaining"] = len(remaining)
(root / f"{out.name}-cleanup.json").write_text(json.dumps(cleanup))
assert not remaining, f"test cards are still occupied by {len(remaining)} process(es)"

offsets = [slot * 40 + offset for slot in range(2 * len(counts)) for offset in (0, 20)]
offsets.extend(range(2 * len(counts) * 40, 2 * len(counts) * 40 + 2))
for port in range(17000, 48680, 800):
    try:
        for offset in offsets:
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", port + offset))
    except OSError:
        continue
    break
else:
    raise RuntimeError("no free test port set")
hardware = root / "source/dispatch/dispatch-release/tests/hardware"
sys.path.insert(0, str(hardware))
import run_ep16_first_hop as runner

warmup, measured = (1, 2) if phase == "smoke" else (10, 50)
sys.argv = ["run_ep16_first_hop.py", "--build", str(root / "dispatch-build"),
            "--output", str(out), "--port", str(port), "--path", mode, "--exchange",
            "--forwarders", "36", "--clock-install", clock,
            "--warmup", str(warmup), "--measured", str(measured)]
if backend == "urma":
    sys.argv.append("--urma")
if phase in ("smoke", "confirm"):
    runner.token_counts = lambda args: counts
with (root / f"{out.name}-controller.log").open("w") as log:
    from contextlib import redirect_stdout, redirect_stderr
    import traceback
    with redirect_stdout(log), redirect_stderr(log):
        try:
            runner.main()
        except Exception:
            traceback.print_exc(file=log)
            raise
cases = json.loads((out / "summary.json").read_text())[mode]
assert set(cases) == set(map(str, counts))
summary = {}
for token in counts:
    case = cases[str(token)]
    qps = min(token, 12)
    assert tuple(case["devices"]) == devices
    assert case["passed"] and case["clock_aligned"] and case["round_end_barrier"]
    assert case["cores_per_target"] == qps and case["forwarders_per_rank"] == 3 * qps
    assert (case["warmup"], case["measured"]) == (warmup, measured)
    assert case["total_bytes_per_round"] == 12 * 4096 * token
    trace = json.loads((out / mode / f"tokens{token}/first-hop.last.trace.json").read_text())
    assert trace["metadata"]["clock_aligned"]
    spans = [event for event in trace["traceEvents"] if event["ph"] == "X"]
    if backend == "mem":
        previous = baseline_results[str(token)]
        assert "backend" not in case
        for field in ("devices", "warmup", "measured", "clock_aligned", "round_end_barrier",
                      "forwarders_per_rank", "cores_per_target", "total_bytes_per_round", "tick_hz"):
            assert case[field] == previous[field], field
        assert len(spans) == 12 * qps
        assert all(span["name"] == "MTE3 send" and span["args"]["round"] == 59
                   and span["dur"] > 0 for span in spans)
        old_bw, new_bw = (item["aggregate_effective_GBps"] for item in (previous, case))
        summary[token] = [
            round(previous["slowest_rank"]["mean_us"], 3),
            round(case["slowest_rank"]["mean_us"], 3),
            round(previous["slowest_rank"]["p95_us"], 3),
            round(case["slowest_rank"]["p95_us"], 3),
            round(old_bw, 3), round(new_bw, 3), round(100 * (new_bw / old_bw - 1), 2),
            round(case["start_skew_us"]["p95_us"], 3),
        ]
        continue
    assert case["backend"] == "urma" and case["tokens_per_wqe"] == 1
    assert case["qps_per_target"] == qps
    assert len(spans) == 24 * qps
    for wqe, cqe in zip(spans[::2], spans[1::2]):
        assert wqe["name"] == "WQE to doorbell" and cqe["name"] == "Doorbell to last CQE"
        assert wqe["args"] == cqe["args"] and wqe["dur"] > 0 and cqe["dur"] > 0
        assert wqe["args"]["round"] == warmup + measured - 1
    ranks = list(case["per_rank"].values())
    summary[token] = [
        round(case["slowest_rank"]["mean_us"], 3),
        round(case["slowest_rank"]["p95_us"], 3),
        round(case["aggregate_effective_GBps"], 3),
        round(case["start_skew_us"]["p95_us"], 3),
        round(max(stat["wqe_to_doorbell"]["mean_us"] for stat in ranks), 3),
        round(max(stat["doorbell_to_cqe"]["mean_us"] for stat in ranks), 3),
    ]
result = dict(revision=revision, runtime_revision=runtime_revision, mode=mode, devices=devices, warmup=warmup,
    measured=measured, clock_aligned=True, round_end_barrier=True, cleanup=cleanup,
    cases=summary, rootinfo=str(rootinfo) if rootinfo else None, result_dir=str(out))
if backend == "mem":
    result.update(backend=backend, baseline_revision="cad038c", same_runtime_path=True,
                  driver_version=driver_version,
                  columns=["baseline_mean_us", "retest_mean_us", "baseline_p95_us", "retest_p95_us",
                           "baseline_GBps", "retest_GBps", "bandwidth_delta_pct", "retest_start_skew_p95_us"])
print(json.dumps(result, separators=(",", ":")))
'''

RUNTIME_BUILD = r"""
set -eo pipefail
root=$1
revision=$2
toolkit=$3
digest=$4
phase=setup
exec 3>&1 >"$root/build.log" 2>&1
trap 'code=$?; printf "%s %s\n" "$phase" "$code" > "$root/build-status.txt"; exit "$code"' EXIT
source "$toolkit"
printf '%s  %s\n' "$digest" "$root/runtime-source.tar.gz" | sha256sum --check --status
python3 - "$root/runtime-source.tar.gz" "$revision" <<'VERIFY'
import sys
import tarfile
with tarfile.open(sys.argv[1], 'r:gz') as archive:
    assert archive.pax_headers['comment'] == sys.argv[2]
VERIFY
phase=extract
mkdir -p "$root/source"
tar -xzf "$root/runtime-source.tar.gz" -C "$root/source"
for dep in spdlog picojson; do
    mkdir -p "$root/source/3rdparty/$dep"
    tar -xzf "$root/$dep.tar.gz" -C "$root/source/3rdparty/$dep"
done
phase=build
cmake -S "$root/source" -B "$root/build" -DCMAKE_BUILD_TYPE=Release \
    -DBUILD_TESTING=OFF -DTILEXR_BUILD_TESTS=OFF -DTILEXR_BUILD_UNITEST=OFF \
    -DTILEXR_BUILD_RDMA=ON -DCMAKE_INSTALL_PREFIX="$root/install"
cmake --build "$root/build" -j8
cmake --install "$root/build"
phase=complete
printf '%s\n' "$revision" > "$root/build-revision"
printf '{"built":true}\n' >&3
"""

def prepare_runtime(host, revision):
    assert re.fullmatch(r"[a-f0-9]{40}", revision)
    root = PurePosixPath(f"/root/ubx-ep16-urma-runtime-{revision[:7]}")
    installed = benchmark.ssh(host, f"if test -f {root}/build-revision; then cat {root}/build-revision; fi")
    if installed:
        assert installed.decode().strip() == revision
        return root / "install"
    with tempfile.TemporaryDirectory(prefix="ubx-urma-runtime-", dir=Path.cwd()) as temporary:
        work = Path(temporary).resolve()
        repository = work / "tilexr"
        build.pin(repository, build.TILEXR, (revision,))
        source = build.archive(work, repository, "runtime-source", revision)
        archives = [source]
        for name, origin in (("spdlog", "https://github.com/gabime/spdlog.git"),
                             ("picojson", "https://github.com/kazuho/picojson.git")):
            submodule = f"3rdparty/{name}"
            metadata, path = build.git(repository, "ls-tree", revision, submodule).split("\t")
            mode, kind, pinned = metadata.split()
            assert (mode, kind, path) == ("160000", "commit", submodule)
            checkout = work / name
            build.pin(checkout, origin, (pinned,))
            archives.append(build.archive(work, checkout, name, pinned))
        benchmark.ssh(host, f"mkdir -p {root}")
        for archive in archives:
            build.remote(host, build.SSH.with_name("scp.exe"), str(archive),
                         f"root@{host}:{root}/{archive.name}", timeout=300)
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        command = shlex.join(["bash", "-s", "--", str(root), revision, ep16_performance.TOOLKIT, digest])
        receipt = json.loads(benchmark.ssh(host, command, payload=RUNTIME_BUILD.encode(),
                                          timeout=1200, stage="EP16 switched-route runtime build"))
        assert receipt["built"]
    return root / "install"

def run(args):
    revision = args["revision"]
    assert re.fullmatch(r"[a-f0-9]{40}", revision)
    mode, phase = args["mode"], args["phase"]
    assert mode in GROUPS and phase in ("build", "smoke", "full", "confirm")
    backend = args.get("backend", "urma")
    assert backend == "urma" or (backend == "mem" and phase in ("full", "confirm"))
    attempt = int(args.get("attempt", 1))
    assert attempt >= 1
    host = ep16_performance.DEFAULT_HOST
    root = PurePosixPath(f"/root/ubx-ep16-urma-{revision[:7]}")
    archived_mem = backend == "mem" and revision == "cad038cb84ebe1ea8fb64390a4693f7a09376a0b"
    if archived_mem:
        root = PurePosixPath("/root/ubx-ep16-first-hop-cad038c")
    clock_root = ep16_performance.CLOCK_ROOT
    runtime_revision = args.get("runtime_revision", build.RUNTIME)
    runtime = ep16_performance.RUNTIME
    if backend == "urma" and mode == "same_zone_across_4p":
        assert runtime_revision != build.RUNTIME, "cross-group test needs the switched-route runtime"
        runtime = prepare_runtime(host, runtime_revision)
    if not archived_mem:
        ep16_performance.prepare(host, root, revision, clock_root, ("src/include",), runtime)
    if phase == "build":
        return dict(built=True, revision=revision, runtime_revision=runtime_revision)
    helpers = Path(__file__).with_name("run_remote.py").read_text(encoding="utf-8")
    stage = "def device_occupants("
    helper = stage + helpers.split(stage, 1)[1].split("\n\ndef occupants(", 1)[0]
    payload = (RUN.replace("def occupying():", helper + "\n\ndef occupying():", 1)).encode()
    library = shlex.quote(f"{runtime}/lib:{runtime}/lib64:{root}/dispatch-build")
    python = shlex.join(["python3", "-", str(root), revision, str(clock_root / "clock-install"),
                         mode, phase, str(attempt), runtime_revision, backend, str(runtime)])
    shell = (f"source {shlex.quote(ep16_performance.TOOLKIT)} >/dev/null && "
             f'export LD_LIBRARY_PATH={library}:"${{LD_LIBRARY_PATH:-}}" && exec {python}')
    return json.loads(benchmark.ssh(host, shlex.join(["bash", "-lc", shell]), payload=payload,
                                    timeout=900, stage=f"EP16 {backend.upper()} {phase} {mode}"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--args-file", type=Path, required=True)
    try:
        args = json.loads(parser.parse_args().args_file.read_bytes())
        if "compare_revisions" in args:
            revisions = args.pop("compare_revisions")
            assert len(revisions) == 2 and args["backend"] == "mem" and args["phase"] == "confirm"
            results = [run(dict(args, revision=revision)) for revision in revisions]
            print(json.dumps(dict(results=results), separators=(",", ":")))
        else:
            print(json.dumps(run(args), separators=(",", ":")))
    except Exception as error:
        print(json.dumps(dict(error_type=type(error).__name__, detail=str(error)[:300])))
        sys.exit(1)
