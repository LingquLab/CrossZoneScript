"""Remove rebuildable files belonging to terminal EP64 runs in this Bridge session."""
import argparse
import filecmp
import gzip
import json
import os
import re
import shlex
import stat
import sys
import zlib
from pathlib import Path, PurePosixPath


def referenced_roots(plan):
    names = {"dg-" + plan[k] for k in ("run", "built_run", "source_dir", "source_run", "baseline_build")
             if plan.get(k)}
    for case in plan.get("comparison", []) + plan.get("paired_routes", []):
        for field in ("checkout", "cache"):
            path = PurePosixPath(case.get(field) or ".")
            if path.parts[:2] == ("/", "tmp") and len(path.parts) > 2:
                names.add(path.parts[2])
    return names


def scope(tasks, archive):
    import native_submit_stages as stages
    from native_saved_tail import read
    split = stages.r36.split
    keep = {"dg-" + split.PREVIOUS, "dg-" + split.RUN, "dg-" + stages.RUN}
    protected_plans = (
        ("ep64-" + stages.RUN, stages.RUN, stages.SHA),
        ("ep64-" + stages.r36.RUN, stages.r36.RUN, stages.r36.SHA),
        ("ep64-last-block-split-prefix-1d7210d", split.RUN + "-paired", split.SHA),
    )
    for task, run, revision in protected_plans:
        plan = read(tasks / task / "1/execution" / (run + ".json"))
        assert (plan["run"], plan["candidate"], plan["base"]) == (run, revision, stages.tail.BASE)
        keep.update(referenced_roots(plan))
    runs, sources, caches = set(), set(), set()
    for directory in tasks.glob("ep64-*/1/execution"):
        receipt = directory / "execution.json"
        exited = receipt.is_file() and read(receipt).get("status") == "EXITED"
        for manifest in directory.glob("*.json"):
            run = manifest.stem
            if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{2,110}", run):
                continue
            state_file = archive / run / "state.json"
            if not state_file.is_file():
                continue
            plan = read(manifest)
            state = read(state_file)
            if (plan.get("run") != run or plan.get("base") != stages.tail.BASE or
                    plan.get("candidate") != state.get("candidate") or state.get("base") != plan["base"]):
                continue
            if not exited or not (state.get("stage") == "complete" or str(state.get("stage")).startswith("failed:")):
                keep.update(referenced_roots(plan))
                continue
            name = "dg-" + run
            runs.add(name)
            if plan.get("candidate_archive_sha256") and plan.get("source_dir") == run + "-src":
                sources.add(name + "-src")
                for flag, suffix in (("control_build", "-control-src"), ("simd_parent_build", "-simd-parent-src")):
                    if plan.get(flag):
                        sources.add(name + suffix)
            for case in plan.get("comparison", []) + plan.get("paired_routes", []):
                path = PurePosixPath(case.get("cache") or ".")
                if path.parent == PurePosixPath("/tmp") / name and re.fullmatch(r"jit-[a-zA-Z0-9_.-]+", path.name):
                    caches.add((name, path.name))
            caches.update((name, default) for default in ("jit-base", "jit-candidate"))
    return dict(runs=sorted(runs-keep), sources=sorted(sources-keep),
                caches=sorted(p for p in caches if p[0] not in keep), protected=sorted(keep))


def identical_gzip(directory_fd, name):
    flags = os.O_RDONLY | os.O_NOFOLLOW
    with os.fdopen(os.open(name, flags, dir_fd=directory_fd), "rb") as raw:
        with os.fdopen(os.open(name+".gz", flags, dir_fd=directory_fd), "rb") as packed:
            with gzip.GzipFile(fileobj=packed) as decoded:
                while True:
                    chunk = raw.read(1024*1024)
                    if decoded.read(1024*1024) != chunk:
                        return False
                    if not chunk:
                        return True


def cleanup(spec, tmp=Path("/tmp")):
    assert tmp.is_absolute() and tmp.resolve() == tmp
    protected = set(spec["protected"])
    runs, sources = set(spec["runs"]), set(spec["sources"])
    assert not (runs | sources) & protected
    assert all(re.fullmatch(r"dg-[a-z0-9][a-z0-9.-]+", name) for name in runs | sources)
    roots = []
    for name, cache in spec["caches"]:
        assert name in runs and re.fullmatch(r"jit-[a-zA-Z0-9_.-]+", cache)
        roots.append(("jit", tmp / name / cache))
    for name in sources:
        build = tmp / name / "build"
        if build.resolve() == build:
            base = build / "pod" if spec.get("pod_only") else build
            roots.extend(("build", p) for p in base.glob("temp.*"))
            if spec.get("pod_only"):
                roots.extend(("build_extension", p) for p in base.glob("lib.*"))
    for name in runs:
        run = tmp / name
        if run.resolve() == run:
            roots.extend(("duplicate_timer", p) for p in run.glob("timer-*"))
    mounts = [Path(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), line.split()[4]))
              for line in Path("/proc/self/mountinfo").read_text().splitlines()]
    before = os.statvfs(tmp)
    dev = tmp.stat().st_dev
    kinds = ("build", "build_extension") if spec.get("pod_only") else ("jit", "build", "duplicate_timer")
    removed = {kind: dict(files=0, allocated_bytes=0) for kind in kinds}
    errors = []
    for kind, root in roots:
        if not root.is_dir() or root.resolve() != root or root.stat().st_dev != dev:
            continue
        if any(m == root or root in m.parents or (m in root.parents and tmp in m.parents) for m in mounts):
            continue
        for directory, _, files, fd in os.fwalk(root, follow_symlinks=False):
            for name in files:
                if kind == "build" and not name.endswith((".o", ".obj", ".o.d", ".d", ".ninja_deps", ".ninja_log")):
                    continue
                if kind == "build_extension" and (Path(directory).parent != root or
                        Path(directory).name not in ("deep_gemm", "deep_gemm_pod") or
                        not re.fullmatch(r"_C(?:\.[A-Za-z0-9_-]+)*\.so", name)):
                    continue
                if kind == "duplicate_timer" and not re.fullmatch(r"rank\d+_timer\.(csv|json)", name):
                    continue
                if kind == "jit" and name.endswith((".log", "_timer.csv", "_timer.json", "_msprof.csv", "_clock_samples.json")):
                    continue
                try:
                    info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                    if not stat.S_ISREG(info.st_mode) or info.st_dev != dev or info.st_nlink != 1:
                        continue
                    if kind == "build_extension":
                        installed = root.parents[2] / "deep_gemm" / name
                        if (installed.resolve() != installed or not installed.is_file() or
                                not filecmp.cmp(installed, Path(directory) / name, shallow=False)):
                            continue
                    if kind == "duplicate_timer":
                        packed = os.stat(name+".gz", dir_fd=fd, follow_symlinks=False)
                        if not stat.S_ISREG(packed.st_mode) or not identical_gzip(fd, name):
                            continue
                        now = os.stat(name+".gz", dir_fd=fd, follow_symlinks=False)
                        if (now.st_ino, now.st_size, now.st_mtime_ns) != (packed.st_ino, packed.st_size, packed.st_mtime_ns):
                            continue
                    current = os.stat(name, dir_fd=fd, follow_symlinks=False)
                    if (current.st_ino, current.st_size, current.st_mtime_ns) != (info.st_ino, info.st_size, info.st_mtime_ns):
                        continue
                    os.unlink(name, dir_fd=fd)
                    removed[kind]["files"] += 1
                    removed[kind]["allocated_bytes"] += info.st_blocks * 512
                except FileNotFoundError:
                    continue
                except (OSError, EOFError, zlib.error) as error:
                    if len(errors) < 4:
                        errors.append(dict(area=root.name, kind=type(error).__name__, errno=getattr(error,"errno",None)))
    fs = os.statvfs(tmp)
    alternate = {}
    for path in (Path("/var/tmp"), Path("/scratch"), Path("/data/tmp"), Path("/workspace/tmp"),
                 Path.home()/".cache", Path("/dev/shm")):
        if path.is_dir():
            other = os.statvfs(path)
            alternate[str(path)] = dict(free_mib=other.f_bavail*other.f_frsize//2**20, noexec=bool(other.f_flag & os.ST_NOEXEC),
                                        separate=path.stat().st_dev != dev, writable=os.access(path, os.W_OK | os.X_OK))
    return dict(before_free_mib=before.f_bavail*before.f_frsize//2**20, after_free_mib=fs.f_bavail*fs.f_frsize//2**20,
                after_free_inodes=fs.f_favail, removed=removed, errors=errors, scratch=alternate)


def run(directory, pod_only=False):
    import native_submit_stages as stages
    tasks = directory.parents[2]
    archive = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge/runs"
    spec = scope(tasks, archive)
    if pod_only:
        original = tasks / "ep64-session-cache-cleanup" / "1/execution"
        assert json.loads((original/"execution.json").read_text(encoding="utf-8-sig"))["status"] == "EXITED"
        initial = json.loads((original/"cleanup-scope.json").read_text(encoding="utf-8"))
        sources = sorted(set(spec["sources"]) & set(initial["sources"]))
        assert sources and all(n.endswith("-src") for n in sources)
        spec.update(sources=sources, runs=[], caches=[], pod_only=True)
    else:
        assert spec["runs"]
    (directory/"cleanup-scope.json").write_text(json.dumps(spec), encoding="utf-8")
    manifest = tasks / ("ep64-"+stages.RUN) / "1/execution" / (stages.RUN+".json")
    sys.argv = [sys.argv[0], "--args-file", str(manifest)]
    import resume
    code = Path(__file__).read_text(encoding="utf-8")
    cmd = shlex.join(["nice","-n","19",resume.cfg["python"],"-B","-c",code,"--node-spec",json.dumps(spec)])
    report = {}
    resume.client = resume.connect()
    try:
        for node in (1,0,2,3,4,5,6,7):
            rc, output = resume.run_node(node, resume.docker(cmd), 600)
            if rc:
                report[node] = dict(rc=rc)
            else:
                report[node] = json.loads(output.strip().splitlines()[-1])
            (directory/"cleanup-result.json").write_text(json.dumps(report), encoding="utf-8")
    finally:
        resume.client.close()
    errors = any(row.get("rc") or row.get("errors") for row in report.values())
    if pod_only:
        report = {node:{k:v for k,v in row.items() if k != "scratch"} for node,row in report.items()}
    print(json.dumps(dict(scoped_runs=len(spec["runs"]), scoped_checkouts=len(spec["sources"]), nodes=report),separators=(",",":")),
          file=sys.stderr if errors else sys.stdout)
    return int(errors)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--node-spec")
    group.add_argument("--args-file", type=Path)
    args = parser.parse_args()
    if args.node_spec:
        print(json.dumps(cleanup(json.loads(args.node_spec)),separators=(",",":")))
    else:
        options = json.loads(args.args_file.read_text(encoding="utf-8-sig"))
        raise SystemExit(run(args.args_file.parent, pod_only=options.get("pod_builds_only") is True))
