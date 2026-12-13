"""Require original native records, host mapping and all timing rows for recovered cluster cases."""
import json
import errno
import os
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace


def combined_rounds(bench, ids):
    from perf_suite.common.benchmark import split_batch_log

    cases = {}
    for path in bench.glob("batch-*/meta.json"):
        run = json.loads(path.read_text())
        selected = {item["case"]["id"] for item in run.get("cases", [])} & ids
        if not selected:
            continue
        if cases.keys() & selected:
            raise ValueError("case appears in two native launches in one attempt")
        by_case = {cid: {} for cid in selected}
        for rank in range(run["world"]):
            log = path.parent / f"rank-{rank}" / "stdout.log"
            if not log.is_file():
                continue
            for cid, lines in split_batch_log(log, selected).items():
                if lines:
                    by_case[cid][rank] = lines
        cases.update(by_case)
    return cases


def reference_file(source, target):
    try:
        os.link(source, target)
    except OSError as exc:
        if exc.errno not in (errno.EXDEV, errno.EPERM, errno.EOPNOTSUPP):
            raise
        shutil.copyfile(source, target)


def prepare_inputs(perf, scratch, lines_by_rank, args):
    # The native worker splits stdout only after its entire group exits.
    # Keep the shared attempt immutable and reuse its original metadata and captures.
    count = args.warmup + args.rounds
    ranks = range(args.dispatch_ep)
    if all((perf / f"rank-{rank}" / "stdout.log").is_file() for rank in ranks):
        return perf
    for rank in ranks:
        lines = lines_by_rank.get(rank, [])
        source = perf / f"rank-{rank}"
        split = source / "stdout.log"
        if not split.is_file() and sum(line.startswith(f"world={args.dispatch_ep} rank={rank} ") for line in lines) < count:
            return None
    for rank in ranks:
        source = perf / f"rank-{rank}"
        view = scratch / f"rank-{rank}"
        view.mkdir(parents=True)
        split = source / "stdout.log"
        if split.is_file():
            reference_file(split, view / "stdout.log")
        else:
            (view / "stdout.log").write_text("\n".join(lines_by_rank[rank]) + "\n", encoding="utf-8")
        reference_file(source / "meta.json", view / "meta.json")
        for index in range(count):
            name = f"capture.rank{rank}.round{index}.records"
            reference_file(source / name, view / name)
    return scratch


def recover_cluster(base,bench,dest,ids,manifest,revision,digest):
    common=base/"src/tests/moonep_combine_ht/perf_suite/common"
    sys.path.insert(0,str(common))
    from cluster_bench import collect_performance_results
    args=SimpleNamespace(warmup=5,rounds=20,dispatch_ep=64,msprof=None,cycles_per_us=manifest["cycles_per_us"])
    combined = combined_rounds(bench, set(ids))
    status = json.loads((bench.parent / "outcome.json").read_text())
    for case in manifest["cases"]:
        cid=case["id"]
        if cid not in ids: continue
        perf=bench/cid/"performance"
        with tempfile.TemporaryDirectory(dir=dest) as tmp:
            stage=Path(tmp)/cid
            stage.mkdir()
            try:
                inputs = prepare_inputs(perf, Path(tmp)/"inputs", combined.get(cid, {}), args)
                if inputs is None:
                    continue
                summary,hosts=collect_performance_results(args,stage,case,inputs)
            except (OSError,ValueError,KeyError,RuntimeError):
                continue
            (stage/"summary.json").write_text(json.dumps(summary,allow_nan=False))
            (stage/"meta.json").write_text(json.dumps({"case":case,"hosts":hosts}))
            (stage/"recovery.json").write_text(json.dumps({"case":cid,"revision":revision,"binary_sha256":digest,
                "attempt":str(bench.parent),"source_manifest":str(bench/"manifest.json"),
                "group_status":"interrupted" if status.get("killed") else "failed",
                "stdout_source":"per_case" if inputs==perf else "per_rank_batch",
                "ranks":64,"warmup":5,"rounds":20,"clock_align":True}))
            try:
                stage.rename(dest/cid)
            except OSError as exc:
                if exc.errno not in (errno.EEXIST, errno.ENOTEMPTY) or not (dest/cid/"recovery.json").is_file():
                    raise
