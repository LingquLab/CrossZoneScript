"""Read back a terminal Dispatch run without starting another simulation."""

import argparse
import csv
import fcntl
import json
from pathlib import Path
import re
from statistics import mean
import subprocess
import sys
import time


def read_json(path):
    return json.loads(path.read_text())


def write_json(path, data):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=True) + "\n")
    temporary.replace(path)


def summarize(entries):
    maximum = max(ticks for ticks, _, _ in entries)
    slowest = [[rank, core] for ticks, rank, core in entries if ticks == maximum]
    return dict(cores=len(entries), mean_ticks=mean(ticks for ticks, _, _ in entries),
                max_ticks=maximum, slowest=slowest)


def analyze(case):
    import ab_run
    import verify

    analysis = case / "analysis-ab"
    analysis.mkdir(exist_ok=True)
    summary_path = analysis / "summary.json"
    profile = read_json(case / "runtime-profile.json")
    event_order = tuple(int(row["id"]) for row in profile["event_slots"])
    if len(set(event_order)) != 31 or (event_order[0], event_order[-1]) != (1, 2):
        raise ValueError("runtime profile lacks the required 31-marker contract")

    def required_events(core):
        omit = {400, 401} if core >= 56 else {200, 201, 300, 301, 302, 500, 501, 600, 601, 602}
        if core != 0:
            omit.update({708, 709})
        return tuple(marker for marker in event_order if marker not in omit)

    verify.CASE = case
    verify.EVENT_ORDER = event_order
    verify.STAGES = {(int(row["begin"]), int(row["end"])): row["stage"]
                     for row in profile["intervals"]}
    verify.required_events = required_events
    ab_run.VERIFY = vars(verify)
    fixed = read_json(case / "fixture-receipt.json")
    state = read_json(case / "sst-state.json")
    summary = {"status": "POSTPROCESSING", "case": str(case), "sst_starts_by_probe": 0,
               "sst_rc": state["sst_rc"], "completion": state["completion"],
               "wall_seconds": state["wall_seconds"], "elf_sha256": fixed["elf_sha256"],
               "clock_alignment": "NOT_VERIFIED", "tick_estimate_ps": 606}
    with (analysis / "postprocess.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if summary_path.is_file() and read_json(summary_path)["status"] == "OUTPUTS_VERIFIED":
            return read_json(summary_path)
        if state.get("sst_rc") != 0 or len(state.get("completion", [])) != 1:
            raise ValueError("simulation has no successful completion receipt")
        if verify.sha(case / "dispatch.o") != state["elf_sha256"] or state["elf_sha256"] != fixed["elf_sha256"]:
            raise ValueError("ELF identities differ between the run and the fixture")
        summary["phase"] = "readback"
        write_json(summary_path, summary)
        existing = case / "bin"
        expected_bins = {f"david_{rank}_{name}.bin"
                         for rank in range(64) for name in verify.OUTPUT_NAMES}
        expected_bins.update(f"david_{rank}_die{die}_{name}.bin"
                             for rank in range(64) for die in (1, 2) for name in ("profile", "diagnostics"))
        if not expected_bins.issubset({path.name for path in existing.glob("*.bin")}):
            log = analysis / "output-generator.log"
            with log.open("wb") as stream:
                completed = subprocess.run(
                    [sys.executable, "-B", "output_generator.py", "v310_config"],
                    cwd=case, stdout=stream, stderr=subprocess.STDOUT, timeout=420,
                )
            if completed.returncode:
                errors = [line.strip()[:230] for line in log.read_text(errors="replace").splitlines()
                          if re.search(r"error|traceback|missing|not found|does not exist", line, re.I)]
                raise ValueError(f"output generator rc={completed.returncode}, errors={errors[-4:]}")
        summary["phase"] = "business"
        write_json(summary_path, summary)
        summary.update(ab_run.validate_business(case, analysis, "tl"))
        summary["phase"] = "profile"
        write_json(summary_path, summary)
        lanes, pairs, failures = verify.profile()
        write_json(analysis / "profile-failures.json", failures)
        if len(lanes) != 4096 or failures:
            raise ValueError(f"profile lanes={len(lanes)}, first errors={failures[:4]}")
        if (pairs["F5.wait_count"], pairs["F8.payload_loop"], pairs["F9.output_completion"]) != (512, 4096, 4096):
            raise ValueError("expected F5, F8 and output completion coverage differs")

        raw = analysis / "valid-stage-pairs.json"
        write_json(raw, lanes)
        durations = {}
        per_chip = {}
        for lane in lanes:
            rank, core = lane["rank"], lane["core"]
            per_chip.setdefault(rank, []).append((core, *lane["intervals"]["module.whole"]))
            for stage, (begin, end) in lane["intervals"].items():
                durations.setdefault(stage, []).append((end - begin, rank, core))
        spans = []
        for rank, cores in sorted(per_chip.items()):
            first = min(tick for _, tick, _ in cores)
            last = max(tick for _, _, tick in cores)
            spans.append(dict(chip=rank, begin_tick=first, end_tick=last,
                              span_ticks=last - first,
                              last_cores=[core for core, _, end in cores if end == last]))
        stats = {stage: summarize(rows) for stage, rows in sorted(durations.items())}
        stats_path = analysis / "stage-stats.json"
        write_json(stats_path, stats)
        spans_path = analysis / "chip-spans.csv"
        with spans_path.open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(spans[0]))
            writer.writeheader()
            writer.writerows(spans)
        other_spans = [span["span_ticks"] for span in spans[1:]]
        summary.update(status="OUTPUTS_VERIFIED", phase="complete", profile_lanes=len(lanes),
                       marker_contract=len(event_order), profile_errors=0, lost_events=0,
                       valid_pair_counts=pairs, loaded_chip_num=64, workers=state["workers"],
                       raw_sha256=verify.sha(raw), stage_stats_sha256=verify.sha(stats_path),
                       spans_sha256=verify.sha(spans_path),
                       max_span=max(spans, key=lambda span: span["span_ticks"]),
                       mean_span_ticks=mean(span["span_ticks"] for span in spans),
                       chip0=spans[0], other_span_min=min(other_spans), other_span_max=max(other_spans),
                       focus={name: {**stats[name], "slowest": stats[name]["slowest"][:8]}
                              for name in ("F5.wait_count", "F8.payload_loop", "module.whole")})
        trace_path = analysis / "dispatch.raw-ticks.perfetto.json"
        if not trace_path.is_file():
            summary["trace_sha256"] = verify.write_perfetto(analysis, lanes)
        else:
            summary["trace_sha256"] = verify.sha(trace_path)
        write_json(summary_path, summary)
    return summary


def recover(container, case):
    from shlex import quote

    if case.parent != Path("/workspace/Testcases") or not re.fullmatch(r"[a-zA-Z0-9_-]+", case.name):
        raise ValueError("case lies outside /workspace/Testcases")
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+", container):
        raise ValueError("unexpected container name")
    prefix = ["docker", "exec", "-i", container]
    state = case / "sst-state.json"
    deadline = time.monotonic() + 4900
    while time.monotonic() < deadline:
        check = subprocess.run([*prefix, "cat", str(state)], capture_output=True, timeout=15)
        if check.returncode == 0:
            data = json.loads(check.stdout)
            if data["status"] == "SST_EXITED":
                break
            if data["status"] not in {"STARTING", "RUNNING"}:
                return dict(status="SST_NOT_SUCCESSFUL", state=data, sst_starts_by_probe=0)
        time.sleep(20)
    else:
        return dict(status="WAIT_TIMEOUT", sst_starts_by_probe=0)

    result = subprocess.run(
        [*prefix, "bash", "-c",
         "source /home/sim/cann-env.sh >/dev/null && source /home/sim/sst-env.sh >/dev/null && "
         "export PYTHONPATH=/home/sim/simulator:${PYTHONPATH:-} && cd " + quote(str(case)) + " && python3 -B -"],
        input=analysis_payload.encode(), capture_output=True, timeout=600,
    )
    if result.returncode:
        return dict(status="POSTPROCESS_CONTAINER_FAILED", rc=result.returncode, sst_starts_by_probe=0)
    return json.loads(result.stdout.splitlines()[-1])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = read_json(parser.parse_args().args_file)
    case = args["case"]
    container = args["container"]
    alias = args["ssh_alias"]
    user = args["ssh_user"]
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+", alias) or not re.fullmatch(r"[a-zA-Z0-9_.-]+", user):
        raise ValueError("unexpected SSH entry")
    folder = Path(__file__).parent
    source = Path(__file__).read_text(encoding="utf-8")
    source = source.rsplit('\nif __name__ == "__main__":', 1)[0]
    compile(source, "remote-recovery", "exec")
    verifier = (folder / "verify.py").read_text(encoding="utf-8")
    campaign = (folder / "ab_run.py").read_text(encoding="utf-8")
    setup = (
        "import sys, types\n"
        "for name, code in (('verify', " + repr(verifier) + "), ('ab_run', " + repr(campaign) + ")):\n"
        "    module = types.ModuleType(name)\n"
        "    sys.modules[name] = module\n"
        "    exec(compile(code, name + '.py', 'exec'), vars(module))\n"
    )
    run = ("\ntry:\n    result=analyze(Path(" + repr(case) + "))\n"
           "except (OSError, KeyError, ValueError, subprocess.SubprocessError) as exc:\n"
           "    result={'status':'POSTPROCESS_FAILED','detail':str(exc)[:450],'sst_starts_by_probe':0}\n"
           "print(json.dumps(result))\n")
    payload = "analysis_payload=" + repr(setup + source + run) + "\n" + source
    payload += "\nprint(json.dumps(recover(" + repr(container) + ", Path(" + repr(case) + "))))\n"
    command = ["ssh", "-T", "-l", user, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
               "-o", "UpdateHostKeys=no", "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=20",
               alias, "python3 -B -"]
    proc = subprocess.run(command, input=payload.encode(), capture_output=True, timeout=5550)
    result = json.loads(proc.stdout) if proc.returncode == 0 else {
        "status": "POSTPROCESS_SSH_FAILED", "rc": proc.returncode, "sst_starts_by_probe": 0}
    print(json.dumps(result, ensure_ascii=True, separators=(",", ":")))


if __name__ == "__main__":
    try:
        main()
    except (OSError, KeyError, ValueError, subprocess.SubprocessError) as exc:
        print(json.dumps({"status": "RECOVERY_DISPATCH_FAILED", "error_type": type(exc).__name__}))
