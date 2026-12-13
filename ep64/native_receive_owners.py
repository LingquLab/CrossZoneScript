"""Compare AIV0 receive ownership with native pure MTE on the same EP64 fleet."""
import argparse
import json
import os
import time
from pathlib import Path

from native_pair_status import BASE
from reduce_window import followup, gain, make_screen, upstream_v0
from simd_bs64 import run_phase


def wait_for_previous(directory, task, seconds=18000):
    receipt = directory.parents[2] / task / "1" / "execution" / "execution.json"
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not receipt.is_file():
            time.sleep(10)
            continue
        status = json.loads(receipt.read_text(encoding="utf-8-sig"))["status"]
        if status == "EXITED":
            return
        if status not in {"STARTING", "RUNNING"}:
            raise RuntimeError(f"{task} fleet handoff unresolved ({status})")
        time.sleep(10)
    raise TimeoutError(f"{task} fleet handoff timed out")


def make_plan(cluster):
    plan, historical, _ = make_screen(cluster)
    run = "native-aiv0-a4046f5-r16"
    folder = "/tmp/dg-" + run
    header = "b82adb49e1eb0f573dd1aeac6672c1b9d7606363821517d910c02d55c3b0143d"
    candidate = dict(label="aiv0-native-mte", route="native-mte", checkout=folder + "-src",
                     cache=folder + "/jit-aiv0", kernel_sha256=header)
    plan["simd_headers"][header] = plan["simd_headers"][historical["kernel_sha256"]]
    plan.update(after_run=plan["run"], after_terminal=["failed:comparison", "complete"],
                source_revision=plan["candidate"], run=run, source_dir=run + "-src",
                candidate="a4046f56ed0f655555843d243a0d0634b031f1e4",
                candidate_archive_sha256="dc3aee7a1e7928e954d5f03a6374f76f9777d699077488ef47d6982357ae0bcb",
                comparison=[dict(case, kind="latency") for case in (historical, candidate)],
                master_port=38689)
    return plan, historical, candidate


def retryable_clock_failure(folder, label, workers):
    if sorted((row['node'], row['rc']) for row in workers) != [(i, 1) for i in range(8)]:
        return False
    for i in range(8):
        path = folder / f"latency-{label}-{i}.log"
        if not path.is_file():
            return False
        log = path.read_text(encoding="utf-8", errors="replace")
        if 'case1/measure: clock calibration failed on ranks' not in log or '"phase": "reference_passed"' not in log:
            return False
    return True


def qualify(first_gain, urma, candidate, measure):
    assert urma["label"] == "upstream-v0" and urma["route"] is None
    result = {}
    if first_gain < 2:
        return result
    label = candidate["label"]
    for name, sizes, endpoints in (("reverse", [32,64,128], (candidate, urma)),
                                   ("outer", [32,128], (urma, candidate))):
        paired = measure(name, [dict(c, kind="latency", bs=sizes) for c in endpoints])
        gains = gain(paired, label, urma["label"])
        assert set(gains) == set(map(str, sizes))
        result[name] = {"latency_us": paired["latency_us"], "gain_us": gains}
        if min(gains.values()) < 2:
            return result
    skew = measure("skew", [dict(candidate, kind="check", routing="skew", bs=[32,64,128])])
    result["skew_correctness"] = skew["correctness"]
    return result


def run(cluster, directory, plan_factory=make_plan, predecessor="ep64-prefetch-2fa2c1b-r15"):
    screen, historical, candidate = plan_factory(cluster)
    assert screen["base"] == BASE
    urma = upstream_v0(screen["run"])
    paired_labels = {urma["label"], candidate["label"]}
    diagnostics = [case for case in screen["comparison"] + screen.get("diagnostic_latency", [])
                   if case["kind"] != "latency" or case["label"] not in paired_labels]
    screen["comparison"] = [dict(c, kind="latency") for c in (urma, candidate)]
    wait_for_previous(directory, predecessor)
    runs = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
    ports = iter(range(screen["master_port"] + 1, screen["master_port"] + 10))
    built_stage = "complete"

    def measure(name, cases):
        plan = followup(screen, name, cases, next(ports))
        plan.update(built_stage=built_stage, after_terminal=[built_stage])
        return run_phase(plan, directory)

    archives = [screen["run"]]
    try:
        first = run_phase(screen, directory)
    except SystemExit:
        folder = runs / screen["run"]
        failed = json.loads((folder / "state.json").read_text(encoding="utf-8"))
        if failed["stage"] != "failed:comparison" or failed["candidate"] != screen["candidate"]:
            raise
        cases = [c for c in screen["comparison"] if "failed:latency-" + c["label"] in failed["failures"]]
        if not cases or len(cases) != len(failed["failures"]):
            raise
        for c in cases:
            if not retryable_clock_failure(folder, c["label"], failed["failures"]["failed:latency-" + c["label"]]):
                raise
        built_stage = failed["stage"]
        retry = measure("clock-retry", cases)
        first = failed
        for key in ("latency_us", "correctness"):
            first[key].update(retry[key])
        archives.append(screen["run"] + "-clock-retry")

    label = candidate["label"]
    first_gain = gain(first, label, urma["label"])["64"]
    result = dict(candidate=screen["candidate"], baseline=urma["label"], baseline_revision=BASE,
                  archives=archives, screen_bs64=first["latency_us"], correctness=first["correctness"],
                  gain_bs64_us=first_gain)
    print(json.dumps(result), flush=True)
    result.update(qualify(first_gain, urma, candidate, measure))
    timer_cases = [dict(c, kind="timer", bs=[64]) for c in screen.get("timer_routes", (historical, candidate))]
    timers = measure("timers", timer_cases + screen.get("extra_timer_cases", []) + diagnostics)
    result["timers_bs64"] = timers["timer"]
    if timers.get("latency_us"):
        result["diagnostic_latency_us"] = timers["latency_us"]
    print(json.dumps(result))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = parser.parse_args()
    run(json.loads(args.args_file.read_text(encoding="utf-8-sig")), args.args_file.parent)
