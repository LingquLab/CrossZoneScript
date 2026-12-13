"""Require original native records, host mapping and all timing rows for recovered cluster cases."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace


def recover_cluster(base,bench,dest,ids,manifest,revision,digest):
    common=base/"src/tests/moonep_combine_ht/perf_suite/common"
    sys.path.insert(0,str(common))
    from cluster_bench import collect_performance_results
    args=SimpleNamespace(warmup=5,rounds=20,dispatch_ep=64,msprof=None,cycles_per_us=manifest["cycles_per_us"])
    for case in manifest["cases"]:
        cid=case["id"]
        if cid not in ids: continue
        perf=bench/cid/"performance"
        if not all((perf/f"rank-{r}"/"stdout.log").is_file() for r in range(64)): continue
        with tempfile.TemporaryDirectory(dir=dest) as tmp:
            stage=Path(tmp)/cid
            stage.mkdir()
            try:
                summary,hosts=collect_performance_results(args,stage,case,perf)
            except (OSError,ValueError,KeyError,RuntimeError):
                continue
            (stage/"summary.json").write_text(json.dumps(summary,allow_nan=False))
            (stage/"meta.json").write_text(json.dumps({"case":case,"hosts":hosts}))
            (stage/"recovery.json").write_text(json.dumps({"case":cid,"revision":revision,"binary_sha256":digest,
                "attempt":str(bench.parent),"source_manifest":str(bench/"manifest.json"),
                "group_status":"interrupted","ranks":64,"warmup":5,"rounds":20,"clock_align":True}))
            stage.rename(dest/cid)
