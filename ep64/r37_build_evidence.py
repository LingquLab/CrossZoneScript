"""Read the R37 build artifacts and R36 terminal worker evidence without launching devices."""
import argparse
import hashlib
import json
import os
import shlex
import shutil
import sys
from pathlib import Path


def probe(checkout, parent, summarize):
    result = {}
    for label, folder in (("candidate", Path(checkout)), ("native_parent", Path(parent))):
        entry = {"directory": folder.is_dir(),
                 "extension_present": any(p.stat().st_size > 0 for p in (folder / "deep_gemm").glob("_C*.so")),
                 "tmp_free_mib": shutil.disk_usage("/tmp").free // 2**20, "sha256": {}}
        for name in ("include/deep_gemm/mega_moe.hpp", "include/deep_gemm/mega_moe_timer_device.hpp",
                     "mega/timer.py"):
            path = folder / "deep_gemm" / name
            if path.is_file():
                entry["sha256"][name] = hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        path = folder / "build-r2.log"
        entry["build_log"] = path.is_file()
        if label == "candidate" and entry["build_log"]:
            with path.open("rb") as stream:
                stream.seek(max(0, path.stat().st_size - 131072))
                log = stream.read().decode(errors="replace")
            info = summarize(log)
            entry.update(signals=info["signals"], diagnostics=info["diagnostics"], codes=info["codes"],
                         killed="killed" in log.lower(), build_log_bytes=path.stat().st_size)
        result[label] = entry
    return result


def workers(saved, tag, entries, sample_log):
    groups = {}
    for entry in entries:
        log = sample_log(saved / f"{tag}-{entry['node']}.log")
        key = json.dumps(dict(rc=entry["rc"], phase=log.get("phase"), signals=log.get("signals", []),
                              codes=log.get("codes", []), diagnostics=log.get("diagnostics", [])[:3],
                              cases=log.get("cases", [])), sort_keys=True)
        groups.setdefault(key, []).append(entry["node"])
    return [dict(nodes=nodes, **json.loads(g)) for g, nodes in groups.items()]


def collect(directory):
    import inspect
    import native_submit_stages as stages
    from native_saved_tail import read
    from r33_failed_workers import sample_log, summarize
    from reduce_stage_pairs import read_node
    root = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge/runs"
    r36, tail = stages.r36, stages.tail
    saved = root / stages.RUN
    tasks = directory.parents[2]
    loc = tasks / ("ep64-" + stages.RUN) / "1/execution"
    manifest = loc / (stages.RUN + ".json")
    plan = read(manifest)
    state = read(saved / "state.json")
    assert read(loc / "execution.json")["status"] == "EXITED"
    assert (plan["run"], plan["candidate"], plan["base"]) == (stages.RUN, stages.SHA, tail.BASE)
    assert (state["stage"], state["candidate"], state["base"]) == ("failed:build-candidate", stages.SHA, tail.BASE)
    assert all(not state[k] for k in ("latency_us", "timer", "correctness"))
    result = dict(run=stages.RUN, candidate=stages.SHA, parent=tail.NATIVE, stage=state["stage"],
                  build_workers=workers(saved, "build-candidate", state["detail"], sample_log),
                  r36_terminal={}, nodes={})
    for suffix in ("-skew", "-reverse-128"):
        phase = root / (r36.RUN + suffix)
        old = read(phase / "state.json")
        assert (old["stage"], old["candidate"], old["base"]) == ("failed:comparison", r36.SHA, tail.BASE)
        result["r36_terminal"][suffix] = {
            tag: workers(phase, tag.removeprefix("failed:"), entries, sample_log)
            for tag, entries in old["failures"].items()}
    oldplan = read(tasks / ("ep64-" + r36.RUN) / "1/execution" / (r36.RUN + ".json"))
    assert (oldplan["candidate"], oldplan["base"]) == (r36.SHA, tail.BASE)
    parent, = (c["checkout"] for c in oldplan["comparison"] if c["kind"] == "latency" and c["label"] == tail.N)
    candidate = "/tmp/dg-" + plan["source_dir"]
    program = ("import hashlib,json,re,shutil,sys\nfrom pathlib import Path\n"
               + inspect.getsource(summarize) + "\n" + inspect.getsource(probe)
               + "\nprint(json.dumps(probe(sys.argv[1],sys.argv[2],summarize)))")
    sys.argv = [sys.argv[0], "--args-file", str(manifest)]
    import resume
    resume.client = None
    try:
        for node in range(8):
            cmd = shlex.join(["nice", "-n", "19", plan["python"], "-c", program, candidate, parent])
            try:
                result["nodes"][node], = read_node(resume, node, cmd)
            except (OSError, EOFError, RuntimeError) as exc:
                result["nodes"][node] = dict(read_error=type(exc).__name__)
    finally:
        if resume.client is not None:
            resume.client.close()
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    print(json.dumps(collect(parser.parse_args().args_file.parent), separators=(",", ":")))
