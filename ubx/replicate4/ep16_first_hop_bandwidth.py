"""Run the pinned EP16 first-hop experiment and save last-round traces on green."""
import argparse
import json
from pathlib import Path, PurePosixPath
import shlex

import benchmark
import ep16_performance


RUN = r'''
root, device_list, run_name, bs_text = sys.argv[1:]
root = Path(root)
devices = [int(device) for device in device_list.split(",")]
bs = int(bs_text)
directory = root / run_name
summary_path = directory / "summary.json"
if not summary_path.is_file():
    deadline = time.monotonic() + 120
    while True:
        with ThreadPoolExecutor(max_workers=len(devices)) as pool:
            busy = [device for device, pids in zip(devices, pool.map(device_occupants, devices)) if pids]
        if not busy:
            break
        if time.monotonic() >= deadline:
            raise RuntimeError(f"NPU occupied after preflight: {busy}")
        time.sleep(5)

    for port in range(17000, 48980, 100):
        try:
            with socket.socket() as control, socket.socket() as memory:
                control.bind(("127.0.0.1", port))
                memory.bind(("127.0.0.1", port+20))
        except OSError:
            continue
        break
    else:
        raise RuntimeError("No free first-hop port pair")
    runner = root / "source/dispatch/dispatch-release/tests/hardware/run_ep16_first_hop.py"
    with (root / f"{run_name}-controller.log").open("w") as log:
        result = subprocess.run(
            [sys.executable, str(runner), "--build", str(root/"dispatch-build"), "--output", str(directory),
             "--port", str(port), "--devices", *map(str, devices), "--bs", str(bs)],
            stdout=log, stderr=subprocess.STDOUT, timeout=300,
        )
    if result.returncode:
        raise RuntimeError(f"BS{bs} first-hop controller exited {result.returncode}")
summary = load_json(summary_path)
assert summary["passed"] and summary["bs"] == bs and summary["forwarders"] == 12
assert summary["source_device"] == devices[0]
assert [case["target_device"] for case in summary["cases"].values()] == devices[1:]
final_round = summary["warmup"] + summary["measured"] - 1
rows = [json.loads(line) for line in (directory / "timings.jsonl").read_text().splitlines()]
last = [row for row in rows if row["round"] == final_round]
assert [row["path"] for row in last] == list(summary["cases"])
print(json.dumps(dict(summary=summary, last=last), separators=(",", ":")))
'''


def write_trace(path, row, summary, revision):
    mode, timings = row["path"], row["cores"]
    assert len(timings) == 12 and all(0 < start < end for start, end in timings)
    source = summary["source_device"]
    target = summary["cases"][mode]["target_device"]
    first = min(start for start, _ in timings)
    scale = 1e6 / summary["tick_hz"]
    trace = [dict(name="process_name", ph="M", pid=source, tid=0,
                  args={"name": f"Device {source} to {target} / {mode}"})]
    for core, (start, end) in enumerate(timings):
        begin = (start - first) * scale
        finish = (end - first) * scale
        lane = dict(pid=source, tid=core)
        trace.extend([
            dict(lane, name="thread_name", ph="M", args={"name": f"AIV {core:02d}"}),
            dict(lane, name="LocalPlanEnd", ph="i", s="t", ts=begin),
            dict(lane, name="FirstHopSend", ph="X", ts=begin, dur=(end - start) * scale),
            dict(lane, name="LocalSenderDrainEnd", ph="i", s="t", ts=finish),
        ])
    metadata = dict(revision=revision, path=mode, round=row["round"], bs=summary["bs"],
                    source_device=source, target_device=target, forwarders=len(timings),
                    bytes_per_round=summary["bytes_per_round"], tick_hz=summary["tick_hz"])
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(dict(traceEvents=trace, displayTimeUnit="us", metadata=metadata),
                                    separators=(",", ":")), encoding="utf-8")
    temporary.replace(path)


def run(args):
    revision, host = args["revision"], args["host"]
    assert host in ep16_performance.TEST_HOSTS and len(revision) == 40 and int(revision, 16) >= 0
    root = PurePosixPath(f"/root/ubx-ep16-first-hop-{revision[:7]}")
    output = Path(args["destination"])
    assert output.is_absolute()
    output.mkdir(parents=True, exist_ok=True)
    ep16_performance.prepare(host, root, revision)
    source = Path(__file__).with_name("run_remote.py").read_text(encoding="utf-8")
    payload = (source.split("def preflight(", 1)[0] + RUN).encode()
    devices = args["devices"]
    retry = int(args.get("retry", 0))
    summary = {}
    for bs in args["batch_sizes"]:
        assert bs in (32, 64, 128, 256)
        run_name = f"bs{bs}" + (f"-retry{retry}" if retry else "")
        library = shlex.quote(f"{ep16_performance.RUNTIME}/lib:{ep16_performance.RUNTIME}/lib64:{root}/dispatch-build")
        python = shlex.join(["python3", "-", str(root), ",".join(map(str, devices)), run_name, str(bs)])
        shell = f"source {shlex.quote(ep16_performance.TOOLKIT)} >/dev/null && export LD_LIBRARY_PATH={library}:\"${{LD_LIBRARY_PATH:-}}\" && exec {python}"
        result = json.loads(benchmark.ssh(host, shlex.join(["bash", "-lc", shell]), payload=payload,
                                          timeout=450, stage=f"EP16 BS{bs} first-hop"))
        stats, rows = result["summary"], result["last"]
        folder = output / f"bs{bs}"
        folder.mkdir(exist_ok=True)
        for row in rows:
            filename = folder / f"{row['path']}.last.trace.json"
            write_trace(filename, row, stats, revision)
            saved = json.loads(filename.read_bytes())
            assert (saved["metadata"]["round"], len(saved["traceEvents"])) == (59, 49)
        (folder / "summary.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
        summary[bs] = {mode: [round(values[field], 3) for field in ("mean_us", "p95_us", "effective_GBps")]
                       for mode, values in stats["cases"].items()}
    return dict(revision=revision, host=host, devices=devices, forwarders=12, last_round=59,
                columns=["mean_us", "p95_us", "GBps"], cases=summary, trace_files=2*len(summary),
                directory=str(output))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_bytes())
    print(json.dumps(run(args), separators=(",", ":")))
