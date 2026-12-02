"""Build and run the EP32 two-group RDMA payload benchmark."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import re
from pathlib import Path, PurePosixPath
import shlex
import statistics
import tempfile
import time

import benchmark
import build
import relay24_traces

HOSTS = ("90.90.93.81", "90.90.93.83")
REVISION = "af8c365875d991cb42dc8079412d626ad7d7ffc4"
LABEL = "replicate4-rdma-two-groups-bs32-" + REVISION[:7]
ROOT = PurePosixPath("/root/ubx-" + LABEL)
PORT = 32500
DEFAULT_HOSTS = HOSTS
SUPPORTED_HOST_PAIRS = (
    DEFAULT_HOSTS, ("90.90.93.83", "90.90.93.86"), ("90.90.93.81", "90.90.93.86"),
    ("90.90.93.81", "90.90.93.188"), ("90.90.93.81", "90.90.93.79"),
    ("90.90.93.188", "90.90.93.79"),
)


def result_label(bs, revision, hosts):
    label = f"replicate4-rdma-two-groups-bs{bs}-{revision[:7]}"
    if hosts == DEFAULT_HOSTS:
        return label
    return "-".join((label, *(host.rsplit(".", 1)[-1] for host in hosts)))


GID_INDEXES = {}
CLOCK_ALIGNED = True
PAYLOAD_LANDING = None
DIRECT_EXPERT_WRITES = None
VERIFY_TRACE_IDENTITY = True
PROFILE_MODE = "full"
ROUTE_MODE = "replicate4"
ROUTE_BLOCKS_PER_ROUND = 2
HERE = Path(__file__).resolve().parent
TOOLKIT = "/usr/local/Ascend/cann-9.2.T101/set_env.sh"
TOOLKIT_BY_HOST = {}

build.CANDIDATE = REVISION
benchmark.HOSTS = HOSTS
benchmark.REVISION = REVISION
benchmark.ROOT = ROOT
benchmark.HARDWARE = ROOT / "source/dispatch/dispatch-release/tests/hardware"
benchmark.RUNTIME_INSTALL = ROOT / "runtime-install"
benchmark.RUNTIME_REVISION = build.RUNTIME


def read_build(host):
    result = benchmark.ssh(host, f"if test -f {ROOT}/build-result.json; then cat {ROOT}/build-result.json; fi")
    if not result:
        return None
    receipt = json.loads(result)
    assert (receipt["built"], receipt["revision"], receipt["runtime_revision"], receipt["clock_revision"]) == (
        True, REVISION, build.RUNTIME, build.CLOCK)
    return receipt


def build_host(host, bundle, digest):
    peer = "root@" + host
    staging = ROOT / "staged-input"
    build.remote(host, build.SSH, peer, f"mkdir -p {ROOT} && mkdir {staging}")
    build.remote(host, build.SSH.with_name("scp.exe"), str(bundle),
                 f"{peer}:{staging}/sources.tar", timeout=300)
    return build_staged(host, digest)


def build_staged(host, digest):
    script = (HERE / "build_two_groups.sh").read_bytes().replace(b"\r\n", b"\n")
    command = shlex.join(["bash", "-s", "--", str(ROOT), REVISION, digest, TOOLKIT_BY_HOST.get(host, TOOLKIT)])
    receipt = json.loads(benchmark.ssh(host, command, payload=script, timeout=1000, stage="build"))
    assert (receipt["built"], receipt["revision"], receipt["runtime_revision"], receipt["clock_revision"]) == (
        True, REVISION, build.RUNTIME, build.CLOCK)
    return receipt


def prepare(pool, reuse_staged=False):
    builds = dict(zip(HOSTS, pool.map(read_build, HOSTS)))
    missing = [host for host, receipt in builds.items() if receipt is None]
    if not missing:
        assert len({receipt["fixture_sha256"] for receipt in builds.values()}) == 1
        return
    if reuse_staged:
        def staged_digest(host):
            archive = ROOT / "staged-input/sources.tar"
            command = (f"test \"$(cat {ROOT}/build-status.txt)\" = 'setup 1' && "
                       f"test ! -e {ROOT}/source && sha256sum {archive}")
            output = benchmark.ssh(host, command, stage="read staged source digest").decode("ascii")
            digest = output.partition(" ")[0]
            assert re.fullmatch(r"[0-9a-f]{64}", digest), f"{host}: invalid staged source digest"
            return digest

        digest, = set(pool.map(staged_digest, missing))
        builds.update(zip(missing, pool.map(lambda host: build_staged(host, digest), missing)))
    else:
        with tempfile.TemporaryDirectory(prefix="ubx-two-groups-", dir=Path.cwd()) as temporary:
            bundle = build.prepare(Path(temporary).resolve())
            digest = hashlib.sha256(bundle.read_bytes()).hexdigest()
            builds.update(zip(missing, pool.map(lambda host: build_host(host, bundle, digest), missing)))
    assert len({receipt["fixture_sha256"] for receipt in builds.values()}) == 1


def verify_runtime_receipt(host):
    code = (
        "import json, pathlib, sys; root=pathlib.Path(sys.argv[1]); "
        "item=json.loads((root/'build-result.json').read_text()); "
        "assert item['runtime_revision']==sys.argv[2]; "
        "(root/'runtime-result.json').write_text(json.dumps(dict("
        "revision=item['runtime_revision'],runtime_sha256=item['runtime_sha256'])))"
    )
    benchmark.ssh(host, shlex.join(["python3", "-c", code, str(ROOT), build.RUNTIME]))


def controller(index, action):
    command = shlex.join([
        "python3", "-", action, str(index), str(PORT), benchmark.OUTPUT.name,
        str(benchmark.RUNTIME_INSTALL), build.RUNTIME, str(ROOT), REVISION, ROUTE_MODE, "require-ok",
        "verify-trace-identity" if VERIFY_TRACE_IDENTITY else "skip-trace-identity",
        PROFILE_MODE,
        "aligned" if CLOCK_ALIGNED else "unaligned",
    ])
    if action == "run":
        lib = ":".join(str(path) for path in (
            benchmark.RUNTIME_INSTALL / "lib", benchmark.RUNTIME_INSTALL / "lib64", ROOT / "dispatch-build"))
        gid = GID_INDEXES.get(HOSTS[index])
        gid_env = f"export TILEXR_RDMA_GID_INDEX={gid} && " if gid is not None else ""
        landing_env = ""
        if PAYLOAD_LANDING is not None:
            single, double = PAYLOAD_LANDING
            landing_env = (f"export UBX_SINGLE_PACKET_DUAL_PERCENT={single} "
                           f"UBX_DOUBLE_PACKET_DUAL_PERCENT={double} && ")
        if DIRECT_EXPERT_WRITES is not None:
            landing_env += f"export UBX_DIRECT_EXPERT_WRITES={int(DIRECT_EXPERT_WRITES)} && "
        toolkit = shlex.quote(TOOLKIT_BY_HOST.get(HOSTS[index], TOOLKIT))
        command = shlex.join(["bash", "-lc",
                              f"source {toolkit} >/dev/null && {gid_env}{landing_env}"
                              f'export LD_LIBRARY_PATH={shlex.quote(lib)}:"${{LD_LIBRARY_PATH:-}}" && exec {command}'])
    rounds = (HERE / "round_count.py").read_text().split('if __name__ == "__main__":', 1)[0]
    remote = (HERE / "run_remote.py").read_text().replace('"90.90.93.188"', f'"{HOSTS[0]}"')
    if HOSTS[index] == "90.90.93.81":
        remote = remote.replace("def occupants():\n    with ThreadPoolExecutor(max_workers=8)",
                                "def occupants():\n    with ThreadPoolExecutor(max_workers=1)")
    if ROUTE_BLOCKS_PER_ROUND != 2:
        remote = remote.replace("target_lane=group, producer=120,",
                                f"target_lane=group, producer={60 * ROUTE_BLOCKS_PER_ROUND},")
        remote = remote.replace("completed=120, cq_consumer=60,",
                                f"completed={60 * ROUTE_BLOCKS_PER_ROUND}, cq_consumer=60,")
    payload = (rounds + "\n" + remote).encode()
    timeouts = {"run": 740, "preflight": 215, "preflight-cleanup": 420}
    return json.loads(benchmark.ssh(HOSTS[index], command, payload=payload,
                                    timeout=timeouts[action], stage=action))


PORT_CHECK = """
import socket
import sys

base = int(sys.argv[1])
try:
    for port in range(base, base + int(sys.argv[2])):
        with socket.socket() as probe:
            probe.bind(("0.0.0.0", port))
except OSError:
    print("false")
else:
    print("true")
"""


def select_port(pool, ports):
    port_count = 1282 if ROUTE_MODE == "replicate16" else 514
    for port in ports:
        assert 1024 <= port <= 65536 - port_count
        command = shlex.join(["python3", "-", str(port), str(port_count)])
        free = list(pool.map(lambda host: json.loads(
            benchmark.ssh(host, command, payload=PORT_CHECK.encode())), HOSTS))
        if all(free):
            return port
    raise RuntimeError("No common free coordination port range")


def wait_idle(pool, idle_wait, cleanup=False):
    deadline = time.monotonic() + idle_wait
    action = "preflight-cleanup" if cleanup else "preflight"
    while True:
        futures = [pool.submit(controller, index, action) for index in range(2)]
        busy = []
        receipts = []
        for future in futures:
            try:
                receipt = future.result()
                assert receipt["idle"] == receipt["healthy"] == 16
                receipts.append(receipt)
            except RuntimeError as error:
                if "NPU occupied after preflight" not in str(error):
                    raise
                busy.append(str(error))
        if not busy:
            return receipts
        if cleanup or time.monotonic() >= deadline:
            raise RuntimeError(" / ".join(busy))
        time.sleep(10)


def collect(pool, destination, output_layout=None, bs=32):
    segments = {"receiver_source_segments_v3": 32, "receiver_server_segments_v1": 2,
                "receiver_global_expert_order_v1": 1}
    output_segments = segments[output_layout] if output_layout else None
    result = destination / LABEL
    assert destination.is_absolute() and destination.is_dir() and not result.exists()
    with tempfile.TemporaryDirectory(prefix=".ubx-two-groups-", dir=destination) as temporary:
        collection = Path(temporary) / "verified"
        collection.mkdir()
        if PROFILE_MODE == "core-total":
            assert output_layout is None
            summary = collect_core_total(pool, collection, bs)
            summary["local_results"] = str(result)
            (collection / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
            collection.rename(result)
            return summary
        summary = relay24_traces.collect(pool, collection, bs, VERIFY_TRACE_IDENTITY)
        route_hashes = set()
        totals = []
        final_peak = (0.0, -1, -1)
        for rank in range(32):
            trace = json.loads((collection / f"rank{rank}/dispatch.last.trace.json").read_bytes())
            metadata = trace["metadata"]
            if VERIFY_TRACE_IDENTITY and output_layout:
                assert metadata["output_layout"] == output_layout and metadata["output_segments"] == output_segments
            route_hashes.add(metadata["route_sha256"])
            durations = [(event["dur"], rank, event["tid"]) for event in trace["traceEvents"]
                         if event.get("ph") == "X" and event["name"] == "core_total"]
            assert len(durations) == 56
            final_peak = max(final_peak, *durations)
            totals.extend(item[0] for item in durations)
        route_hash, = route_hashes
        us, rank, core = final_peak
        summary.update(payload_distribution="rank_group_8", profile_mode="full",
                       route_distribution=ROUTE_MODE, route_qps_verified=32 * benchmark.ROUTE_QPS_PER_RANK[ROUTE_MODE],
                       coordinator_port=PORT, hosts=list(HOSTS), runtime_revision=build.RUNTIME,
                       rdma_gid_indexes=GID_INDEXES, route_sha256=route_hash, core_total_samples=32*50*56, local_results=str(result),
                       trace_count=32+int(summary["slowest"]["round"] != 59),
                       last_round=dict(rank=rank, aiv=core, max_us=us, mean_us=statistics.mean(totals)))
        if output_layout:
            if VERIFY_TRACE_IDENTITY:
                peak = json.loads((collection / summary["slowest"]["trace"]).read_bytes())["metadata"]
                assert (peak["output_layout"], peak["output_segments"]) == (output_layout, output_segments)
            summary.update(output_layout=output_layout, output_segments=output_segments)
        (collection / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        collection.rename(result)
    return summary


def collect_core_total(pool, collection, bs, profile_mode="core-total"):
    list(pool.map(lambda index: benchmark.collect(index, collection, VERIFY_TRACE_IDENTITY,
                                                   clock_aligned=CLOCK_ALIGNED), range(2)))
    if CLOCK_ALIGNED:
        verified = benchmark.read_verifier().analyze(collection, REVISION, bs, list(HOSTS))
        assert verified["passed"] and verified["clock_aligned"]
        assert verified["profile_mode"] == profile_mode
        assert verified["stage_details_enabled"] == (profile_mode == "full")
    else:
        for host_index in range(2):
            receipt = json.loads((collection / f"host{host_index}-result.json").read_text())
            assert (receipt["revision"], receipt["host_index"], receipt["warmup"], receipt["measured"]) == (
                REVISION, host_index, 10, 50)
            assert receipt["passed"] and not receipt["clock_aligned"]
            assert receipt["profile_mode"] == profile_mode and not receipt["stage_details_enabled"]
            assert [rank["rank"] for rank in receipt["ranks"]] == list(range(16 * host_index, 16 * (host_index + 1)))
            assert all(rank["verified"] and rank["verified_rounds"] == 60 for rank in receipt["ranks"])
        verified = dict(passed=True, revision=REVISION, bs=bs, warmup=10, measured=50,
                        verified_ranks=32, clock_aligned=False, shared_targets_verified=False,
                        profile_mode=profile_mode, stage_details_enabled=False)
    rank_spans = [[] for _ in range(50)]
    core_durations, route_hashes = [], set()
    for rank in range(32):
        directory = collection / f"rank{rank}"
        rows = json.loads((directory / "core-total-records.json").read_text(encoding="utf-8"))
        if not CLOCK_ALIGNED:
            assert len(rows) == 60
            for index, row in enumerate(rows):
                assert (row["revision"], row["rank"], row["bs"], row["round"]) == (REVISION, rank, bs, index)
                assert row["warmup"] == (index < 10) and row["tick_hz"] == 1000000000
                assert [core["core"] for core in row["cores"]] == list(range(56))
                assert all(0 < core["start"] < core["end"] for core in row["cores"])
                route_hashes.add(row["route_sha256"])
        for timings, row in zip(rank_spans, rows[10:]):
            cores = row["cores"]
            timings.append((max(c["end"] for c in cores) - min(c["start"] for c in cores)) / 1000)
            if not CLOCK_ALIGNED:
                core_durations.extend((core["end"] - core["start"]) / 1000 for core in cores)
    assert all(len(row) == 32 for row in rank_spans)
    if not CLOCK_ALIGNED:
        route_hash, = route_hashes
        verified.update(group_stats={"all": benchmark.timings(core_durations)}, route_sha256=route_hash)
    return dict(verified, coordinator_port=PORT, trace_count=32, rdma_gid_indexes=GID_INDEXES,
                rank_span=benchmark.timings([span for row in rank_spans for span in row]),
                round_rank_max=benchmark.timings([max(row) for row in rank_spans]))


def main(args):
    global HOSTS, LABEL, PORT, GID_INDEXES, REVISION, ROOT, VERIFY_TRACE_IDENTITY, ROUTE_MODE, ROUTE_BLOCKS_PER_ROUND
    global PAYLOAD_LANDING, DIRECT_EXPERT_WRITES, PROFILE_MODE, CLOCK_ALIGNED
    global TOOLKIT_BY_HOST
    CLOCK_ALIGNED = args.get("clock_aligned", True)
    PAYLOAD_LANDING = args.get("payload_landing")
    DIRECT_EXPERT_WRITES = args.get("direct_expert_writes")
    assert DIRECT_EXPERT_WRITES is None or type(DIRECT_EXPERT_WRITES) is bool
    if PAYLOAD_LANDING is not None:
        assert len(PAYLOAD_LANDING) == 2 and all(type(p) is int and 0 <= p <= 100 for p in PAYLOAD_LANDING)
    VERIFY_TRACE_IDENTITY = args.get("verify_trace_identity", True)
    PROFILE_MODE = args.get("profile_mode", "full")
    assert PROFILE_MODE in ("full", "core-total")
    assert CLOCK_ALIGNED or PROFILE_MODE == "core-total"
    ROUTE_MODE = args.get("route_mode", "replicate4")
    ROUTE_BLOCKS_PER_ROUND = int(args.get("route_blocks_per_round", 2))
    assert ROUTE_MODE in ("replicate4", "replicate16") and ROUTE_BLOCKS_PER_ROUND in (1, 2)
    bs = int(args.get("bs", 32))
    assert bs in (32, 64, 128, 256)
    HOSTS = tuple(args.get("hosts", DEFAULT_HOSTS))
    assert HOSTS in SUPPORTED_HOST_PAIRS
    TOOLKIT_BY_HOST = args.get("toolkit_by_host", {})
    assert set(TOOLKIT_BY_HOST) <= set(HOSTS)
    benchmark.HOSTS = HOSTS
    GID_INDEXES = {host: int(index) for host, index in args.get("gid_indexes", {}).items()}
    assert set(GID_INDEXES) <= set(HOSTS) and all(0 <= index <= 255 for index in GID_INDEXES.values())
    if "revision" in args:
        REVISION = args["revision"]
        assert len(REVISION) == 40 and all(c in "0123456789abcdef" for c in REVISION)
    build_tag = args.get("build_tag", "")
    assert not build_tag or re.fullmatch(r"[a-z0-9-]+", build_tag)
    root_name = "ubx-replicate4-rdma-two-groups-bs32-" + REVISION[:7]
    ROOT = PurePosixPath("/root") / (f"{root_name}-{build_tag}" if build_tag else root_name)
    build.CANDIDATE = benchmark.REVISION = REVISION
    benchmark.ROOT = ROOT
    benchmark.HARDWARE = ROOT / "source/dispatch/dispatch-release/tests/hardware"
    benchmark.RUNTIME_INSTALL = ROOT / "runtime-install"
    LABEL = result_label(bs, REVISION, HOSTS)
    PORT = int(args.get("port", 32500))
    run_name = args.get("run_name", f"full-bs{bs}-f50")
    assert re.fullmatch(rf"full-bs{bs}-f50(?:-[a-z0-9-]+)?", run_name)
    benchmark.OUTPUT = ROOT / run_name
    if args.get("saved_summary"):
        summary = json.loads(Path(args["saved_summary"]).read_text(encoding="utf-8"))
        assert summary["revision"] == REVISION and summary["bs"] == bs
        return summary
    with ThreadPoolExecutor(max_workers=2) as pool:
        if args.get("mode", "initial") == "initial":
            prepare(pool, reuse_staged=args.get("reuse_staged", False))
        if args.get("mode") != "collect":
            list(pool.map(verify_runtime_receipt, HOSTS))
            PORT = select_port(pool, args.get("ports", [PORT]))
            preflight = wait_idle(pool, int(args.get("idle_wait", 240)), args.get("cleanup", False))
            results = list(pool.map(lambda index: controller(index, "run"), range(2)))
            assert all(result["passed"] and result["route_qps_verified"] == 16 * benchmark.ROUTE_QPS_PER_RANK[ROUTE_MODE] for result in results)
        summary = collect(pool, Path(args["destination"]), args.get("output_layout"), bs)
        if args.get("mode") != "collect" and args.get("cleanup", False):
            summary["cleanup"] = [
                dict(host=host, term_sent=receipt["term_sent"], kill_sent=receipt["kill_sent"])
                for host, receipt in zip(HOSTS, preflight)
            ]
            (Path(summary["local_results"]) / "summary.json").write_text(
                json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    print(json.dumps(main(args), separators=(",", ":")))
