"""Screen penultimate-block half sends on the 512-byte native path."""
import argparse
import csv
import gzip
import json
import os
import shlex
import sys
from collections import defaultdict
from pathlib import Path

RUN = "native-domain-half-37673ef-r33"
SHA = "37673efcc0fb12307a94bb05c3d8b9b4946baa19"
LABEL = "domain-half-native-mte"


def trace_rank(rows, rank):
    parts = defaultdict(list)
    for row in rows:
        assert int(row["rank"]) == rank
        event = row["family"]
        if event in ("AIV_COMBINE_HALF_SUBMIT", "AIV_COMBINE_BLOCK"):
            assert row["lane"] == "AIV1" and int(row["rows"]) == 1
            block, core = int(row["m_block"]), int(row["core"])
            parts[block,core].append((int(row["start_cycle"]), int(row["producer_end_cycle"] or row["end_cycle"]),
                                      event == "AIV_COMBINE_HALF_SUBMIT", int(row["pass_id"])))
    assert set(parts) == {(b,c) for b in range(6) for c in range(32)}
    whole = low_first = high_first = 0
    leads = []
    for (block, _), events in parts.items():
        events.sort()
        if len(events) == 2:
            assert all(not early and mask == 0 for _, _, early, mask in events)
            whole += 2
            continue
        assert block == 4 and len(events) == 4
        mask = events[0][3]
        assert mask in (1,2)
        assert [(early,m) for _,_,early,m in events] == [(True,mask)]*2 + [(False,3^mask)]*2
        assert events[1][1] <= events[2][0]
        leads += [events[i+2][0] - events[i][1] for i in (0,1)]
        low_first += 2 * (mask == 1)
        high_first += 2 * (mask == 2)
    assert whole + low_first + high_first == 384
    return dict(whole=whole, low_first=low_first, high_first=high_first, lead_cycles=leads)


def node_counts(node, folder):
    case, = Path(folder).glob("case*_bs64_shared1")
    output = {}
    for rank in range(node*8,node*8+8):
        path = case / f"rank{rank:04d}_timer.csv.gz"
        stream = gzip.open(path, "rt", newline="") if path.is_file() else path.with_suffix("").open(newline="")
        with stream:
            output[rank] = trace_rank(csv.DictReader(stream), rank)
    return output


def counts(directory, plan):
    from native_saved_tail import distribution
    from reduce_stage_pairs import read_node
    sys.argv = [sys.argv[0], "--args-file", str(directory / (plan["run"]+".json"))]
    import resume
    assert resume.candidate == SHA and resume.cfg["run"] == plan["run"]
    script = Path(__file__).read_text(encoding="utf-8")
    samples = {}
    resume.client = None
    try:
        for node in range(8):
            command = shlex.join([plan["python"],"-c",script,"--node",str(node),"--folder",resume.run_output+"/timer-"+LABEL])
            data, = read_node(resume, node, command)
            assert set(map(int,data)) == set(range(8*node,8*node+8))
            samples.update(data)
    finally:
        if resume.client is not None:
            resume.client.close()
    result = {key: sum(r[key] for r in samples.values()) for key in ("whole","low_first","high_first")}
    leads = [gap for r in samples.values() for gap in r["lead_cycles"]]
    result["early_submit_end_to_second_start_us"] = distribution(leads) if leads else {"n": 0}
    return result


def make_plan(cluster):
    from last_block_v0_sentinel import make_plan as aligned_plan
    plan, (urma, _, _, native) = aligned_plan(cluster)
    folder = "/tmp/dg-" + RUN
    native = dict(native, checkout=folder+"-control-src", cache=folder+"/jit-parent")
    candidate = dict(native, label=LABEL, checkout=folder+"-src", cache=folder+"/jit-domain",
                     kernel_sha256="899fe7f425b26222f817d7ec9660ee9f8a9ca0632965cb775ba0deee6b136d62")
    urma = dict(urma, cache=folder+"/jit-v0")
    plan["simd_headers"][candidate["kernel_sha256"]] = plan["simd_headers"][native["kernel_sha256"]]
    plan.pop("last_block_mte_percent")
    cases = [dict(c,kind=kind) for kind in ("latency","timer") for c in (urma,candidate,native)]
    cases.append(dict(candidate, label="skew-domain-half", kind="check", bs=[32,64,128], routing="skew"))
    plan.update(run=RUN, candidate=SHA, source_dir=RUN+"-src", master_port=39271, bs=[64],
                candidate_archive_sha256="15433c8bfaaacfe141b5b9a93a05b2f2be8b390cc8cb21944f86ccad903bbf48",
                comparison=cases)
    return plan, urma, candidate, native


def retry_plan(old, state):
    from last_block_v0_sentinel import NATIVE
    from native_saved_tail import BASE
    from reduce_window import followup
    assert (old["run"],old["base"],old["candidate"],old["control_build"]["revision"]) == (RUN,BASE,SHA,NATIVE)
    assert (state["stage"],state["base"],state["candidate"]) == ("failed:comparison",BASE,SHA)
    assert not any(state.get(k) for k in ("correctness","latency_us","timer"))
    expected = {"failed:"+c["kind"]+"-"+c["label"] for c in old["comparison"] if c["kind"] != "timer"}
    assert set(state["failures"]) == expected
    for workers in state["failures"].values():
        assert sorted((w["node"],w["rc"]) for w in workers) == [(i,143) for i in range(8)]
    cases = old["comparison"]
    assert (cases[0]["kind"],cases[0]["label"]) == ("latency","upstream-v0")
    plan = followup(old,"retry-143",cases,39371)
    plan.update(built_stage=state["stage"],after_terminal=[state["stage"]],stop_on_error=False,
                stop_after_failed_cases=["failed:latency-upstream-v0"])
    return plan


def main(directory, retry=False):
    import last_block_transport as old
    from last_block_v0_sentinel import NATIVE
    from native_receive_owners import qualify, wait_for_previous
    from native_saved_tail import BASE, read
    from reduce_window import followup
    from simd_bs64 import run_phase
    if retry:
        wait_for_previous(directory, "ep64-aligned-tail-four-checkpoint-r34-r35", seconds=43200)
    else:
        wait_for_previous(directory, "ep64-last-block-512-and-native-2900fc8")
    loc = directory.parents[2] / "ep64-last-block-mte-and-split-176b6c9" / "1" / "execution"
    cluster = read(loc / (old.RUN+".json"))
    assert (cluster["candidate"],cluster["base"]) == (old.SHA,BASE)
    plan, urma, candidate, native = make_plan(cluster)
    if retry:
        from r33_failed_workers import summarize
        from ready_tail_and_checkpoint import measure as measure_retry
        runs = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
        first_loc = directory.parents[2] / ("ep64-"+RUN) / "1" / "execution"
        original = read(first_loc / (RUN+".json"))
        assert read(first_loc/"execution.json")["status"] == "EXITED"
        plan = retry_plan(original, read(runs/RUN/"state.json"))
        state = measure_retry(directory,plan)
        if state["stage"] != "complete":
            failures = {}
            for tag, nodes in state["failures"].items():
                groups = {}
                for w in nodes:
                    path = runs / plan["run"] / (tag.removeprefix("failed:")+"-"+str(w["node"])+".log")
                    log = summarize(path.read_text(encoding="utf-8",errors="replace")) if path.is_file() else {}
                    info = dict(rc=w["rc"],phase=log.get("phase",{}).get("phase"),signals=log.get("signals",[]),
                                diagnostics=log.get("diagnostics",[])[:1])
                    groups.setdefault(json.dumps(info,sort_keys=True),[]).append(w["node"])
                failures[tag] = [dict(nodes=group,**json.loads(key)) for key,group in groups.items()]
            print(json.dumps(dict(run=plan["run"],candidate=SHA,benchmark_stage=state["stage"],
                                  latency_us=state["latency_us"],correctness=state["correctness"],failures=failures)))
            return
    else:
        state = run_phase(plan, directory)
    gain = round(state["latency_us"][urma["label"]]["64"]["p50"] - state["latency_us"][LABEL]["64"]["p50"], 3)
    fleet = {}
    for c in (urma,candidate,native):
        label = c["label"]
        assert state["correctness"][label] == dict(reference="DeepEP + grouped GEMMs",ranks=64,bs=[64],routing="balanced")
        f = state["timer"][label]["64"]["fleet"]
        assert f["nonself_payload_bytes"] == 247726080 and f["byte_count_source"] == "expert_recv_count"
        if c != urma:
            assert f["mte_rows"] == f["payload_rows"] == 24576
        fleet[label] = {key:f[key] for key in ("first_send_to_kernel_end_us","nonself_payload_GBs_per_rank")}
    assert state["correctness"]["skew-domain-half"] == dict(reference="DeepEP + grouped GEMMs",ranks=64,bs=[32,64,128],routing="skew")
    print(json.dumps(dict(candidate=SHA,parent=NATIVE,urma=BASE,run=plan["run"],bs64_latency_us=state["latency_us"],
                          gain_p50_vs_urma_us=gain,fleet=fleet,correctness=state["correctness"]),separators=(",",":")),flush=True)
    def measure(name, cases):
        if name == "skew":
            return {"correctness": {LABEL:state["correctness"]["skew-domain-half"]}}
        phase = followup(plan,name,cases,plan["master_port"]+{"reverse":1,"outer":2}[name])
        return run_phase(phase,directory)
    qualified = qualify(gain,urma,candidate,measure)
    print(json.dumps(dict(run=plan["run"],half_sends=counts(directory,plan),qualification=qualified),separators=(",",":")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file",type=Path)
    parser.add_argument("--node",type=int)
    parser.add_argument("--folder")
    args = parser.parse_args()
    if args.node is None:
        request = json.loads(args.args_file.read_text(encoding="utf-8-sig"))
        main(args.args_file.parent, retry=request.get("retry_fleet_143") is True)
    else:
        print(json.dumps(node_counts(args.node,args.folder),separators=(",",":")))
