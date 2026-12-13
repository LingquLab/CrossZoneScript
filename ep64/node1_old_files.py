"""Count allocated bytes in this session's inactive node 1 scratch directories."""
import argparse
import json
import os
import re
import shlex
import stat
import sys
from collections import Counter
from pathlib import Path


def inventory(spec, tmp):
    assert tmp.is_absolute() and tmp.resolve() == tmp
    mounts = {Path(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), line.split()[4]))
              for line in Path("/proc/self/mountinfo").read_text().splitlines()}
    totals, by_run = Counter(), Counter()
    device = tmp.stat().st_dev
    seen = set()
    files = 0
    for group in ("sources", "runs"):
        for name in spec[group]:
            assert re.fullmatch(r"dg-[a-z0-9][a-z0-9.-]+", name)
            base = tmp / name
            if not base.is_dir() or base.resolve() != base or base in mounts:
                continue
            for directory, dirs, names, fd in os.fwalk(base, follow_symlinks=False):
                parent = Path(directory)
                dirs[:] = [d for d in dirs if parent / d not in mounts]
                for child in names:
                    try:
                        info = os.stat(child, dir_fd=fd, follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    key = (info.st_dev, info.st_ino)
                    if key in seen or not stat.S_ISREG(info.st_mode) or info.st_dev != device:
                        continue
                    seen.add(key)
                    files += 1
                    path = (parent / child).relative_to(base)
                    area = path.parts[0]
                    if group == "sources":
                        if area == "build":
                            category = "build/" + (path.parts[1].split(".")[0] if len(path.parts) > 1 else "other")
                        elif child.endswith(".so") or child.endswith(".pyc"):
                            category = "checkout_" + path.suffix[1:]
                        else:
                            category = "checkout_other"
                    elif re.fullmatch(r"rank\d+_timer\.(csv|json)(\.gz)?", child):
                        category = "rank_" + child.split("_", 1)[1]
                    elif area.startswith("jit-"):
                        category = "jit"
                    elif child.endswith(".log"):
                        category = "logs"
                    elif child.endswith((".csv", ".json")):
                        category = "other_samples"
                    else:
                        category = "other_run_files"
                    allocated = info.st_blocks * 512
                    totals[category] += allocated
                    by_run[name, category] += allocated
    fs = os.statvfs(tmp)
    return dict(free_mib=fs.f_bavail * fs.f_frsize // 2**20, files=files,
                allocation_bytes=dict(totals.most_common()),
                largest=[dict(root=name, kind=kind, bytes=b) for (name, kind), b in by_run.most_common(16)])


def missing_messages(log):
    if not log.is_file():
        return {"log_exists": False}
    with log.open("rb") as stream:
        head = stream.read(128 * 1024)
        if stream.tell() < log.stat().st_size:
            stream.seek(max(len(head), log.stat().st_size - 128 * 1024))
            head += b"\n" + stream.read(128 * 1024)
    result = []
    for line in head.decode(errors="replace").splitlines():
        match = re.search(r"no such file or directory|cannot open shared object file|not found", line, re.I)
        if not match or re.search(r"password|credential|secret|token[=:]|bearer\s|authorization|://", line, re.I):
            continue
        item = line[max(0, match.start()-160):match.end()+160].strip()
        item = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "<host>", item)
        item = re.sub(r"[\x00-\x1f\x7f]", " ", item)
        if item not in result and len(result) < 4:
            result.append(item)
    return {"log_exists": True, "messages": result}


def collect(directory):
    from native_saved_tail import read
    from reduce_stage_pairs import read_node
    from session_cache_cleanup import scope
    import split_prefix_validation as split

    tasks = directory.parents[2]
    archived = tasks / "ep64-session-cache-cleanup" / "1/execution"
    assert read(archived / "execution.json")["status"] == "EXITED"
    initial = read(archived / "cleanup-scope.json")
    current = scope(tasks, Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge/runs")
    spec = {k: sorted(set(initial[k]) & set(current[k])) for k in ("sources", "runs")}
    assert all(not set(names).intersection(current["protected"]) for names in spec.values())
    run = split.RUN + "-paired-after-r37"
    source = tasks / "ep64-split-pair-bs64-bs128-after-r37-shm" / "1/execution"
    assert read(source / "execution.json")["status"] == "EXITED"
    prior = source / (run + ".json")
    plan = read(prior)
    assert (plan["run"], plan["candidate"], plan["base"]) == (run, split.SHA, split.BASE)
    sys.argv = [sys.argv[0], "--args-file", str(prior)]
    import resume
    resume.client = None
    try:
        command = shlex.join(["nice", "-n", "19", resume.cfg["python"], "-I", "-B", "-c",
                              Path(__file__).read_text(encoding="utf-8"), "--node-scope", json.dumps(spec)])
        result, = read_node(resume, 1, command)
        failures = {}
        for label in (split.SPLIT, split.V0, split.ALL):
            tag = "latency-" + label
            log = resume.node_output(1) + "/" + tag + "/worker.log"
            cmd = shlex.join([plan["python"], "-I", "-B", "-c", Path(__file__).read_text(encoding="utf-8"),
                              "--worker-log", log])
            worker, = read_node(resume, 1, cmd)
            failures[label] = dict(worker=worker, launcher=missing_messages(resume.job / (tag+"-1.log")))
    finally:
        if resume.client is not None:
            resume.client.close()
    return dict(node=1, scoped_runs=len(spec["runs"]), scoped_checkouts=len(spec["sources"]),
                split_run=run, split_missing_file=failures, **result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--args-file", type=Path)
    group.add_argument("--node-scope")
    group.add_argument("--worker-log", type=Path)
    args = parser.parse_args()
    if args.node_scope:
        result = inventory(json.loads(args.node_scope), Path("/tmp"))
    elif args.worker_log:
        result = missing_messages(args.worker_log)
    else:
        result = collect(args.args_file.parent)
    print(json.dumps(result, separators=(",", ":")))
