"""Run the pinned suite with an exact selection of cases and capture local rank exit codes."""
import json
import os
from pathlib import Path
import runpy
import shlex
import subprocess
import sys

from matrix import CLUSTER, case_id, entry


def main():
    src, suite, selection, *options = sys.argv[1:]
    src = Path(src).resolve()
    ids = json.loads(Path(selection).read_text())
    suite_main = entry(src,suite)
    timeout_option = "--timeout" if suite in CLUSTER else "--case-timeout"
    if timeout_option not in options:
        options.extend([timeout_option, "7200"])
    out = Path(options[options.index("--output")+1])
    if os.environ.get("TILEXR_MSPROF_PIPELINE") == "1":
        from msprof_pipeline import mark_validation
        mark_validation(src, suite, ids, options, out.parent)
    elif os.environ.get("TILEXR_CAMPAIGN_TIMING") == "msprof":
        gate = Path(__file__).with_name("pipeline-handoff.request")
        if gate.exists():
            from msprof_pipeline import handoff
            if handoff(gate, out.parent):
                return
    checkpoints = {}
    if "--dry-run" not in options and "--msprof" not in options:
        from checkpoint import recover, attach
        checkpoints = recover(src.parent, out.parent.parent, suite, ids)
        ids = [cid for cid in ids if cid not in checkpoints]
        (out.parent/"hardware-selection.json").write_text(json.dumps(ids))
        if not ids:
            attach(out,checkpoints)
            return
    expected = set(ids)
    if suite in CLUSTER:
        for cid in ids:
            options.extend(["--case",cid])
    else:
        sys.path.insert(0,str(src/"tests/moonep_combine_ht"))
        from perf_suite.common import benchmark
        original = benchmark.benchmark
        def selected(parser, args, cases, *rest, **kw):
            subset = [row for row in cases if case_id(row) in expected]
            if len(subset)!=len(expected) or {case_id(row) for row in subset}!=expected:
                raise ValueError("selected IDs differ from the upstream matrix")
            return original(parser,args,subset,*rest,**kw)
        benchmark.benchmark = selected
    class RankProcess(subprocess.Popen):
        def wait(self, *args, **kwargs):
            code = super().wait(*args,**kwargs)
            cmd = self.args
            if isinstance(cmd,(list,tuple)) and cmd[0]=="timeout":
                app = next((arg for arg in cmd if str(arg).startswith("--application=")), None)
                native = shlex.split(app.partition("=")[2]) if app else cmd
                if "--rank" in native:
                    rank = int(native[native.index("--rank")+1])
                    (out.parent/f"rank-{rank}.exit").write_text(str(code))
            return code
    subprocess.Popen = RankProcess
    sys.argv = [str(suite_main),*options]
    try:
        runpy.run_path(str(suite_main),run_name="__main__")
    finally:
        if checkpoints:
            attach(out,checkpoints)


if __name__=="__main__":
    main()
