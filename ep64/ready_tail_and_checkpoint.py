"""Test final-block row batching and an early prefix checkpoint with paired controls."""
import argparse
import json
import os
import re
import shlex
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

import aligned_tail_timing
from last_block_transport import V0, ALL, BASE, SPLIT
from last_block_v0_sentinel import RUN as OLD, SHA as OLD_SHA, NATIVE, chunks_by_route
from native_receive_owners import wait_for_previous
from native_saved_tail import distribution, read
from reduce_stage_pairs import read_node
from reduce_window import followup

RUN = "aligned-tail-four-checkpoint-r34-r35"
PURE = "c2edafd0fdc79fd57a524471b15181517c76c38b"
MIXED = "9383d6890258ced455fa6a38bfba222e125e3513"
N, P, M = "native-mte-512", "native-tail-four", "early-prefix-checkpoint"


def make_plan(old):
    assert (old["candidate"],old["base"],old["control_build"]["revision"]) == (OLD_SHA,BASE,NATIVE)
    cases = {c["label"]:c for c in old["comparison"] if c["kind"]=="latency"}
    root = "/tmp/dg-" + RUN
    def endpoint(parent, label, checkout, kernel):
        return dict(cases[parent],label=label,checkout=root+checkout,kernel_sha256=kernel,cache=root+"/jit-"+label)
    pure = endpoint(N,P,"-src","5beed004edc49cb26ac85c6ed74cb0dd3367002a62a4fbea80dc22f53ea500de")
    mixed = endpoint(ALL,M,"-control-src","fbbdc625e30ea239e806c7971e18a5e56f2648bd898820b1bb330c0f2c6a383f")
    endpoints = [cases[V0],cases[N],pure,cases[ALL],mixed]
    comparison = [dict(c,kind=kind) for kind in ("latency","timer") for c in endpoints]
    plan = dict(old,run=RUN,candidate=PURE,source_dir=RUN+"-src",master_port=39341,bs=[64,128],
                candidate_archive_sha256="0c50078a80edcd18418d4dd30273ffdfc4a90dc3396bba88a780705652bd1544",
                control_build=dict(revision=MIXED,archive_sha256="9bf7fcd2b4194940878437680e12829bc7dc44f27830fdd367399d0d631ba458"),
                after_run=OLD,reference_run=OLD,source_revision=OLD_SHA,after_terminal=["failed:comparison"],
                stop_on_error=False,last_block_mte_percent={V0:0,ALL:100,M:100},comparison=comparison)
    plan["simd_headers"] = dict(old["simd_headers"])
    for c,parent in ((pure,N),(mixed,ALL)):
        plan["simd_headers"][c["kernel_sha256"]]=plan["simd_headers"][cases[parent]["kernel_sha256"]]
    return plan,endpoints


def measure(directory,plan):
    manifest = directory / (plan["run"]+".json")
    manifest.write_text(json.dumps(plan),encoding="utf-8")
    with (directory/(plan["run"]+".log")).open("wb") as log:
        run = subprocess.run([sys.executable,str(Path(__file__).with_name("resume.py")),"--args-file",str(manifest)],
                             stdout=log,stderr=subprocess.STDOUT)
    state = read(Path(os.environ["LOCALAPPDATA"])/"MegaMoEBridge"/"runs"/plan["run"]/"state.json")
    assert (state["candidate"],state["base"]) == (plan["candidate"],plan["base"])
    assert state["stage"] in ("complete","failed:comparison"), state["stage"]
    assert (run.returncode == 0) == (state["stage"] == "complete")
    return state


def ranked_tails(plan,manifest,state):
    available = [c["label"] for c in plan["comparison"] if c["kind"] == "timer" and c["label"] in state["timer"]]
    if not available:
        return {}
    sys.argv = [sys.argv[0],"--args-file",str(manifest)]
    import resume
    script = Path(aligned_tail_timing.__file__).read_text(encoding="utf-8")
    folders = {label:resume.run_output+"/timer-"+label for label in available}
    records = defaultdict(list)
    resume.client = None
    try:
        for node in range(8):
            cmd = shlex.join(["nice","-n","19",plan["python"],"-c",script,"--node",str(node),"--folders",json.dumps(folders)])
            data, = read_node(resume,node,cmd)
            for tag in available:
                for bs in ("64","128"):
                    rows = data[tag][bs]
                    assert len(rows) == 8
                    for i,row in enumerate(rows):
                        expected = int(bs)
                        if tag not in (P,N):
                            route = state["timer"][tag][bs]["tail_routes"][str(8*node+i)]
                            expected = route["mte"]["5"]
                        assert row["rows"] == expected
                    records[tag,bs].extend(rows)
    finally:
        if resume.client is not None:
            resume.client.close()
    result = {}
    for (tag,bs), ranks in records.items():
        fields = ("tail_mte_window","last_send_marker_from_rank_start","last_send_marker_to_kernel_end",
                  "last_doorbell_minus_last_tail_mte")
        summary = {k:distribution([r["rank_events"][k] for r in ranks]) for k in fields if k in ranks[0]["rank_events"]}
        gaps = [gap for r in ranks for gap in r["lanes"].get("tail_same_core_row_gap",[])]
        if tag in (P,N):
            assert len(gaps) == 64*(int(bs)-32)
            summary["tail_same_core_row_gap"] = distribution(gaps)
        result.setdefault(tag,{})[bs] = summary
    if plan.get("aligned_split_revision"):
        import send_row_intervals
        native_folders = {tag:folders[tag] for tag in (N,P) if tag in folders}
        sender = Path(send_row_intervals.__file__).read_text(encoding="utf-8")
        if native_folders:
            resume.client = None
            try:
                for bs in (64,128):
                    nodes = []
                    command = ["nice","-n","19",plan["python"],"-c",sender]
                    for node in range(8):
                        cmd = shlex.join(command+[str(node),json.dumps(native_folders),str(bs)])
                        row, = read_node(resume,node,cmd)
                        nodes.append(row)
                    for tag in native_folders:
                        profile = send_row_intervals.summarize(nodes,tag,False,bs)
                        result[tag][str(bs)]["sender_intervals"] = {k:profile["intervals"][k] for k in
                            ("submit","first_to_last","same_block_gap","cross_block_gap","cross_gap_after_observed_ready")}
            finally:
                if resume.client is not None:
                    resume.client.close()
    return result


def report(state,order):
    times = state["latency_us"]
    for label in times:
        assert state["correctness"][label] == dict(reference="DeepEP + grouped GEMMs",ranks=64,bs=order,routing="balanced")
    gains = {label:{b:round(times[V0][b]["p50"]-v["p50"],3) for b,v in cases.items()}
             for label,cases in times.items() if label!=V0 and V0 in times}
    return dict(stage=state["stage"],failed=list(state.get("failures",{})),latency_us=times,gain_vs_urma_us=gains)


def retry_plan(directory):
    import split_prefix_validation as split
    roots = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
    tasks = directory.parents[2]
    paired = split.RUN+"-paired"
    old = read(tasks/("ep64-"+RUN)/"1"/"execution"/(RUN+".json"))
    other = read(tasks/"ep64-last-block-split-prefix-1d7210d"/"1"/"execution"/(paired+".json"))
    assert (old["run"], old["candidate"], old["control_build"]["revision"], old["base"]) == (RUN,PURE,MIXED,BASE)
    assert (other["run"], other["candidate"], other["base"]) == (paired,split.SHA,BASE)
    check = read(roots/split.RUN/"state.json")
    assert check["candidate"] == split.SHA and check["correctness"]["stock-split"] == dict(
        reference="DeepEP + grouped GEMMs", ranks=64, bs=[64,128], routing="balanced")
    for conf in (old,other):
        state = read(roots/conf["run"]/"state.json")
        tags = {"failed:latency-"+c["label"] for c in conf["comparison"] if c["kind"] == "latency"}
        assert (state["stage"], state["candidate"], state["base"]) == ("failed:comparison", conf["candidate"], BASE)
        assert set(state["failures"]) == tags and not state["latency_us"]
        assert all(sorted((w["node"],w["rc"]) for w in rows) == [(n,143) for n in range(8)]
                   for rows in state["failures"].values())
    endpoints = [c for c in old["comparison"] if c["kind"] == "latency"]
    assert [c["label"] for c in endpoints] == [V0,N,P,ALL,M]
    bounded, = [c for c in other["comparison"] if c["kind"] == "latency" and c["label"] == SPLIT]
    assert bounded["kernel_sha256"] == split.HEADER and other["last_block_mte_percent"][SPLIT] == 50
    endpoints.insert(2,bounded)
    cases = [dict(c,kind=kind) for kind in ("latency","timer") for c in endpoints]
    plan = followup(old,"with-split-retry",cases,39401)
    plan.update(built_stage="failed:comparison",after_terminal=["failed:comparison"],
                aligned_split_revision=split.SHA, observe_worker_termination=True,
                stop_after_failed_cases=["failed:latency-"+V0])
    plan["simd_headers"] = {**old["simd_headers"],split.HEADER:other["simd_headers"][split.HEADER]}
    plan["last_block_mte_percent"] = {**old["last_block_mte_percent"],SPLIT:50}
    return plan,endpoints


def baseline_failures(run,state):
    from r33_failed_workers import sample_log
    saved = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs" / run
    groups = defaultdict(list)
    for row in state["failures"]["failed:latency-"+V0]:
        path = saved / f"latency-{V0}-{row['node']}.log"
        log = sample_log(path)
        output = path.read_text(encoding="utf-8",errors="replace") if path.is_file() else ""
        events = re.findall(r"^container_event=(kill|stop|die|oom|restart) signal=([0-9A-Z]*) exit=(\d*)\s*$",output,re.M)
        query_rc = re.findall(r"^container_event_query_rc=(\d+)\s*$",output,re.M)
        item = dict(rc=row["rc"],phase=log.get("phase",{}),signals=log.get("signals",[]),
                    container_query_rc=query_rc,container_events=events[:8])
        groups[json.dumps(item,sort_keys=True)].append(row["node"])
    return [dict(nodes=nodes,**json.loads(key)) for key,nodes in groups.items()]


def main(directory, retry=False):
    if retry:
        wait_for_previous(directory,"ep64-r33-retry-after-143",seconds=43200)
        plan,endpoints = retry_plan(directory)
    else:
        wait_for_previous(directory,"ep64-last-block-split-prefix-1d7210d")
        plan,endpoints = original_plan(directory)
    run = plan["run"]
    first = measure(directory,plan)
    if retry and "failed:latency-"+V0 in first["failures"]:
        print(json.dumps(dict(run=run,case=V0,failures=baseline_failures(run,first))),file=sys.stderr)
        raise SystemExit(1)
    forward = report(first,[64,128])
    result = dict(run=run,pure=PURE,pure_parent=NATIVE,hybrid=MIXED,hybrid_parent=OLD_SHA,urma=BASE,forward=forward)
    if retry:
        result["split"] = plan["aligned_split_revision"]
        if all(tag in first["timer"] for tag in (V0,ALL,SPLIT)):
            result["tail_512B_units"] = {b:chunks_by_route(first,b) for b in ("64","128")}
    fleet = {}
    for tag,cases in first["timer"].items():
        for bs,case in cases.items():
            f = case["fleet"]
            assert f["byte_count_source"] == "expert_recv_count" and f["nonself_payload_bytes"] == int(bs)*3870720
            if tag in (N,P):
                assert f["mte_rows"] == f["payload_rows"] == int(bs)*384
            if tag == M and ALL in first["timer"]:
                assert case["tail_routes"] == first["timer"][ALL][bs]["tail_routes"]
            fleet.setdefault(tag,{})[bs] = {k:f[k] for k in ("first_send_to_kernel_end_us","nonself_payload_GBs_per_rank")}
    result["fleet"] = fleet
    measured = set(first["latency_us"])
    if V0 in measured and measured.intersection((P,M,SPLIT)):
        reverse_cases = [dict(c,kind="latency",bs=[128,64]) for c in reversed(endpoints) if c["label"] in measured]
        reverse = followup(plan,"reverse",reverse_cases,plan["master_port"]+1)
        reverse.update(built_stage=first["stage"],after_terminal=[first["stage"]])
        second = measure(directory,reverse)
        result["reverse"] = report(second,[128,64])
        winners = [c for c in endpoints if c["label"] in (P,M) and
                   all(min(x["gain_vs_urma_us"].get(c["label"],{"absent":-1}).values())>=2 for x in (forward,result["reverse"]))]
        if winners:
            checks = [dict(c,kind="latency",bs=[32,64,128]) for c in [endpoints[0],*winners]]
            checks += [dict(c,kind="check",bs=[32,64,128],routing="skew",label="skew-"+c["label"]) for c in winners]
            extra = followup(plan,"qualification",checks,plan["master_port"]+2)
            extra.update(built_stage=first["stage"],after_terminal=[first["stage"]])
            extra["last_block_mte_percent"] = dict(plan["last_block_mte_percent"],**{"skew-"+M:100})
            qual = measure(directory,extra)
            result["qualification"] = dict(measurements=report(qual,[32,64,128]),reference=qual["correctness"])
    print(json.dumps(result,separators=(",",":")),flush=True)
    print(json.dumps(dict(run=run,tail_timing=ranked_tails(plan,directory/(run+".json"),first)),separators=(",",":")))
    phases = {"forward": forward}
    if "reverse" in result:
        phases["reverse"] = result["reverse"]
    if "qualification" in result:
        phases["qualification"] = result["qualification"]["measurements"]
    failed = {name:phase["failed"] for name,phase in phases.items() if phase["stage"] != "complete"}
    if failed:
        print(json.dumps(dict(run=run,pure=PURE,hybrid=MIXED,failed=failed)), file=sys.stderr)
        raise SystemExit(1)


def original_plan(directory):
    loc = directory.parents[2]/"ep64-last-block-512-and-native-2900fc8"/"1"/"execution"
    return make_plan(read(loc/(OLD+".json")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file",type=Path,required=True)
    args = parser.parse_args()
    main(args.args_file.parent,retry=read(args.args_file).get("retry_with_split") is True)
