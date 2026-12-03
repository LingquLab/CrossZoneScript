"""Run the pinned single-AIV EP16 first-hop experiments and keep traces on green."""
import argparse
import io
import json
from pathlib import Path, PurePosixPath
import shlex
import tarfile

import benchmark
import ep16_performance

TARGETS = {"within_4p": 1, "same_zone_across_4p": 4}
TOKENS = (1, 4, 8, 16)
FIELDS = ("mean_us", "p95_us", "effective_GBps")

RUN = r'''
root, mode, target, run_name, revision = sys.argv[1:]
root = Path(root)
directory = root / run_name
assert (root / "build-revision").read_text().strip() == revision
if not (directory / "summary.json").is_file():
    devices = (0, int(target))
    deadline = time.monotonic() + 120
    while True:
        with ThreadPoolExecutor(max_workers=2) as pool:
            busy = [device for device, pids in zip(devices, pool.map(device_occupants, devices)) if pids]
        if not busy:
            break
        if time.monotonic() >= deadline:
            raise RuntimeError(f"NPU occupied after preflight: {busy}")
        time.sleep(5)
    offsets = [slot * 40 + step for slot in range(8) for step in (0, 20)]
    for port in range(17000, 48680, 400):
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
        result = subprocess.run(
            [sys.executable, str(runner), "--build", str(root / "dispatch-build"),
             "--output", str(directory), "--port", str(port), "--path", mode],
            stdout=log, stderr=subprocess.STDOUT, timeout=600,
        )
    if result.returncode:
        raise RuntimeError(f"{mode} first-hop controller exited {result.returncode}")
'''


def collect(host, remote, output, mode, target):
    trace_paths = {f"{mode}/tokens{tokens}/first-hop.last.trace.json" for tokens in TOKENS}
    expected = trace_paths | {"summary.json"}
    command = shlex.join(["tar", "-cz", "-C", str(remote), *sorted(expected)])
    data = benchmark.ssh(host, command, timeout=60, stage="collect first-hop traces")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as bundle:
        members = bundle.getmembers()
        assert len(members) == len(expected) and {member.name for member in members} == expected
        assert all(member.isfile() for member in members)
        files = {member.name: bundle.extractfile(member).read() for member in members}
    summary = json.loads(files["summary.json"])
    assert set(summary) == {mode} and set(summary[mode]) == set(map(str, TOKENS))
    cases = {}
    for tokens in TOKENS:
        case = summary[mode][str(tokens)]
        assert case["passed"] and (case["path"], case["source_device"], case["target_device"]) == (mode, 0, target)
        assert (case["forwarders"], case["tokens"], case["bytes_per_round"]) == (1, tokens, 4096 * tokens)
        assert (case["warmup"], case["measured"], case["tick_hz"]) == (10, 50, 1_000_000_000)
        events = json.loads(files[f"{mode}/tokens{tokens}/first-hop.last.trace.json"])["traceEvents"]
        send, = (event for event in events if event["ph"] == "X")
        trace = send["args"]
        assert (trace["round"], trace["path"], trace["target_device"], trace["tokens"]) == (59, mode, target, tokens)
        assert 0 < trace["issue_begin"] < trace["drain_end"] and send["dur"] > 0
        cases[tokens] = [round(case[field], 3) for field in FIELDS]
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
    ep16_performance.prepare(host, root, revision)
    helpers = Path(__file__).with_name("run_remote.py").read_text(encoding="utf-8")
    payload = (helpers.split("def occupants(", 1)[0] + RUN).encode()
    library = shlex.quote(f"{ep16_performance.RUNTIME}/lib:{ep16_performance.RUNTIME}/lib64:{root}/dispatch-build")
    paths = args.get("paths", list(TARGETS))
    assert paths and len(paths) == len(set(paths)) and set(paths) <= TARGETS.keys()
    attempt = int(args.get("attempt", 1))
    assert attempt >= 1
    cases = {}
    for mode in paths:
        target = TARGETS[mode]
        run_name = f"mte3-{mode}-{attempt}"
        python = shlex.join(["python3", "-", str(root), mode, str(target), run_name, revision])
        shell = (f"source {shlex.quote(ep16_performance.TOOLKIT)} >/dev/null && "
                 f'export LD_LIBRARY_PATH={library}:"${{LD_LIBRARY_PATH:-}}" && exec {python}')
        benchmark.ssh(host, shlex.join(["bash", "-lc", shell]), payload=payload,
                      timeout=760, stage=f"EP16 {mode}")
        cases[mode] = collect(host, root / run_name, output, mode, target)
    return dict(revision=revision, host=host, source=0, targets={mode: TARGETS[mode] for mode in paths},
                forwarders=1, last_round=59, warmup=10, measured=50, columns=FIELDS,
                cases=cases, trace_files=4 * len(paths), directory=str(output))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_bytes())
    print(json.dumps(run(args), separators=(",", ":")))
