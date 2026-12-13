"""Test final-block row batching and an early prefix checkpoint with paired controls."""
import argparse
import json
import os
import shlex
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

import aligned_tail_timing
from last_block_transport import V0, ALL, BASE
from last_block_v0_sentinel import RUN as OLD, SHA as OLD_SHA, NATIVE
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
    return result


def report(state,order):
    times = state["latency_us"]
    for label in times:
        assert state["correctness"][label] == dict(reference="DeepEP + grouped GEMMs",ranks=64,bs=order,routing="balanced")
    gains = {label:{b:round(times[V0][b]["p50"]-v["p50"],3) for b,v in cases.items()}
             for label,cases in times.items() if label!=V0 and V0 in times}
    return dict(stage=state["stage"],failed=list(state.get("failures",{})),latency_us=times,gain_vs_urma_us=gains)


def main(directory):
    wait_for_previous(directory,"ep64-last-block-split-prefix-1d7210d")
    loc = directory.parents[2]/"ep64-last-block-512-and-native-2900fc8"/"1"/"execution"
    plan,endpoints = make_plan(read(loc/(OLD+".json")))
    first = measure(directory,plan)
    forward = report(first,[64,128])
    result = dict(run=RUN,pure=PURE,pure_parent=NATIVE,hybrid=MIXED,hybrid_parent=OLD_SHA,urma=BASE,forward=forward)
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
    if V0 in measured and measured.intersection((P,M)):
        reverse_cases = [dict(c,kind="latency",bs=[128,64]) for c in reversed(endpoints) if c["label"] in measured]
        reverse = followup(plan,"reverse",reverse_cases,39342)
        reverse.update(built_stage=first["stage"],after_terminal=[first["stage"]])
        second = measure(directory,reverse)
        result["reverse"] = report(second,[128,64])
        winners = [c for c in endpoints if c["label"] in (P,M) and
                   all(min(x["gain_vs_urma_us"].get(c["label"],{"absent":-1}).values())>=2 for x in (forward,result["reverse"]))]
        if winners:
            checks = [dict(c,kind="latency",bs=[32,64,128]) for c in [endpoints[0],*winners]]
            checks += [dict(c,kind="check",bs=[32,64,128],routing="skew",label="skew-"+c["label"]) for c in winners]
            extra = followup(plan,"qualification",checks,39343)
            extra.update(built_stage=first["stage"],after_terminal=[first["stage"]])
            extra["last_block_mte_percent"] = dict(plan["last_block_mte_percent"],**{"skew-"+M:100})
            qual = measure(directory,extra)
            result["qualification"] = dict(measurements=report(qual,[32,64,128]),reference=qual["correctness"])
    print(json.dumps(result,separators=(",",":")),flush=True)
    print(json.dumps(dict(run=RUN,tail_timing=ranked_tails(plan,directory/(RUN+".json"),first)),separators=(",",":")))
    phases = {"forward": forward}
    if "reverse" in result:
        phases["reverse"] = result["reverse"]
    if "qualification" in result:
        phases["qualification"] = result["qualification"]["measurements"]
    failed = {name:phase["failed"] for name,phase in phases.items() if phase["stage"] != "complete"}
    if failed:
        print(json.dumps(dict(run=RUN,pure=PURE,hybrid=MIXED,failed=failed)), file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file",type=Path,required=True)
    main(parser.parse_args().args_file.parent)
