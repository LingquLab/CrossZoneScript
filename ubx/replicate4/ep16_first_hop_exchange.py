"""Measure pinned EP16 four-card exchanges and keep last-round traces on green."""
import argparse
import io
import json
from pathlib import Path, PurePosixPath
import shlex
import tarfile

import benchmark
import ep16_performance

GROUPS = {"within_4p": (0, 1, 2, 3), "same_zone_across_4p": (0, 4, 8, 12)}
TOKENS = (1, 4, 8, 16, 32)
TOKENS12 = TOKENS + (64, 128, 256, 512)

RUN = r'''
root, mode, device_list, run_name, revision, forwarder_limit, clock_install = sys.argv[1:]
root = Path(root)
directory = root / run_name
assert (root / "build-revision").read_text().strip() == revision
if not (directory / "summary.json").is_file():
    devices = tuple(map(int, device_list.split(",")))
    deadline = time.monotonic() + 120
    while True:
        with ThreadPoolExecutor(max_workers=len(devices)) as pool:
            busy = [device for device, pids in zip(devices, pool.map(device_occupants, devices)) if pids]
        if not busy:
            break
        if time.monotonic() >= deadline:
            raise RuntimeError(f"NPU occupied after preflight: {busy}")
        time.sleep(5)
    case_count = 18 if forwarder_limit != "1" else 10
    offsets = [slot * 40 + step for slot in range(case_count) for step in (0, 20)]
    if clock_install:
        offsets.extend((case_count * 40, case_count * 40 + 1))
    for port in range(17000, 48680, 800):
        try:
            for offset in offsets:
                with socket.socket() as probe:
                    probe.bind(("127.0.0.1", port + offset))
        except OSError:
            continue
        break
    else:
        raise RuntimeError("No free first-hop port set")
    runner = root / "source/dispatch/dispatch-release/tests/hardware/run_ep16_first_hop.py"
    with (root / f"{run_name}-controller.log").open("w") as log:
        command = [sys.executable, str(runner), "--build", str(root / "dispatch-build"),
                   "--output", str(directory), "--port", str(port), "--path", mode, "--exchange"]
        if forwarder_limit != "1":
            command.extend(["--forwarders", forwarder_limit])
        if clock_install:
            command.extend(["--clock-install", clock_install])
        result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=860)
    if result.returncode:
        raise RuntimeError(f"{mode} first-hop controller exited {result.returncode}")
'''


def collect(host, remote, output, mode, devices, forwarder_limit, counts):
    trace_paths = {f"{mode}/tokens{tokens}/first-hop.last.trace.json" for tokens in counts}
    expected = trace_paths | {"summary.json"}
    command = shlex.join(["tar", "-cz", "-C", str(remote), *sorted(expected)])
    data = benchmark.ssh(host, command, timeout=60, stage="collect four-card traces")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as bundle:
        members = bundle.getmembers()
        assert len(members) == len(expected) and {member.name for member in members} == expected
        assert all(member.isfile() for member in members)
        files = {member.name: bundle.extractfile(member).read() for member in members}
    summary = json.loads(files["summary.json"])
    assert set(summary) == {mode} and set(summary[mode]) == set(map(str, counts))
    cases = {}
    for tokens in counts:
        case = summary[mode][str(tokens)]
        assert case["passed"] and case["path"] == mode and tuple(case["devices"]) == devices
        dedicated = forwarder_limit == 36
        partition = min(12 if dedicated else forwarder_limit, tokens)
        forwarders = 3 * partition if dedicated else partition
        assert (case["forwarders_per_rank"], case["tokens_per_peer"]) == (forwarders, tokens)
        if dedicated:
            assert case["clock_aligned"] and case["round_end_barrier"]
            assert case["cores_per_target"] == partition
        assert case["bytes_per_rank"] == 3 * 4096 * tokens
        assert case["total_bytes_per_round"] == 12 * 4096 * tokens
        assert (case["warmup"], case["measured"], case["tick_hz"]) == (10, 50, 1_000_000_000)
        assert set(case["per_rank"]) == set(map(str, devices))
        trace = json.loads(files[f"{mode}/tokens{tokens}/first-hop.last.trace.json"])
        assert trace["metadata"]["clock_aligned"] == dedicated
        spans = [event for event in trace["traceEvents"] if event["ph"] == "X"]
        assert [(event["pid"], event["tid"]) for event in spans] == [
            (device, core) for device in devices for core in range(forwarders)]
        for span in spans:
            device, core = span["pid"], span["tid"]
            lane = core % partition
            core_tokens = (lane + 1) * tokens // partition - lane * tokens // partition
            targets = {devices[(devices.index(device) + 1 + core // partition) % len(devices)]} if dedicated else \
                set(devices) - {device}
            args = span["args"]
            assert (args["round"], args["source_device"], args["tokens_per_peer"]) == (59, device, core_tokens)
            assert args["path"] == mode and set(args["target_devices"]) == targets
            assert 0 < args["issue_begin"] < args["drain_end"] and span["dur"] > 0
        slowest = case["slowest_rank"]
        cases[tokens] = dict(
            forwarders=forwarders,
            slowest=[round(slowest[field], 3) for field in ("mean_us", "p95_us")],
            GBps=round(case["aggregate_effective_GBps"], 3),
            ranks=[[round(case["per_rank"][str(device)][field], 3) for field in ("mean_us", "p95_us")]
                   for device in devices],
        )
        if dedicated:
            skew = case["start_skew_us"]
            cases[tokens]["start_skew"] = [round(skew[field], 3) for field in ("mean_us", "p95_us", "max_us")]
    for path in trace_paths:
        destination = output / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(files[path])
    (output / mode / "summary.json").write_bytes(files["summary.json"])
    return cases


def run(args):
    revision, host = args["revision"], args["host"]
    assert host == ep16_performance.DEFAULT_HOST and len(revision) == 40 and int(revision, 16) >= 0
    root = PurePosixPath(f"/root/ubx-ep16-first-hop-{revision[:7]}")
    output = Path(args["destination"])
    assert output.is_absolute()
    output.mkdir(parents=True, exist_ok=True)
    forwarder_limit = int(args.get("forwarders", 1))
    assert forwarder_limit in (1, 12, 36)
    clock_root = ep16_performance.CLOCK_ROOT if forwarder_limit == 36 else None
    ep16_performance.prepare(host, root, revision, clock_root)
    helpers = Path(__file__).with_name("run_remote.py").read_text(encoding="utf-8")
    payload = (helpers.split("def occupants(", 1)[0] + RUN).encode()
    library = shlex.quote(f"{ep16_performance.RUNTIME}/lib:{ep16_performance.RUNTIME}/lib64:{root}/dispatch-build")
    counts = TOKENS12 if forwarder_limit > 1 else TOKENS
    clock_install = str(clock_root / "clock-install") if clock_root else ""
    paths = args.get("paths", list(GROUPS))
    assert paths and len(paths) == len(set(paths)) and set(paths) <= GROUPS.keys()
    attempt = int(args.get("attempt", 1))
    assert attempt >= 1
    cases = {}
    for mode in paths:
        devices = GROUPS[mode]
        run_name = f"exchange{forwarder_limit}-{mode}-{attempt}"
        device_list = ",".join(map(str, devices))
        python = shlex.join(["python3", "-", str(root), mode, device_list, run_name, revision, str(forwarder_limit), clock_install])
        shell = (f"source {shlex.quote(ep16_performance.TOOLKIT)} >/dev/null && "
                 f'export LD_LIBRARY_PATH={library}:"${{LD_LIBRARY_PATH:-}}" && exec {python}')
        benchmark.ssh(host, shlex.join(["bash", "-lc", shell]), payload=payload,
                      timeout=1020, stage=f"EP16 {mode}")
        cases[mode] = collect(host, root / run_name, output, mode, devices, forwarder_limit, counts)
    return dict(revision=revision, host=host, devices={mode: GROUPS[mode] for mode in paths},
                max_forwarders_per_rank=forwarder_limit, last_round=59, warmup=10, measured=50,
                clock_aligned=bool(clock_root), latency_columns=["mean_us", "p95_us"],
                start_skew_columns=["mean_us", "p95_us", "max_us"], cases=cases,
                trace_files=len(counts) * len(paths), directory=str(output))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_bytes())
    print(json.dumps(run(args), separators=(",", ":")))
