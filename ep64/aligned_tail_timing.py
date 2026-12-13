"""Read same-rank and same-core timing of the last Combine block in the aligned run."""
import argparse
import csv
import gzip
import json
import os
import shlex
import sys
from collections import defaultdict
from pathlib import Path


def rank_timing(rows, rank, bs):
    tail = defaultdict(list)
    doorbells = defaultdict(list)
    cqe = defaultdict(list)
    polls = defaultdict(list)
    gmm2 = []
    kernel = []
    for row in rows:
        assert int(row["rank"]) == rank
        family, lane = row["family"], row["lane"]
        core = int(row["core"])
        start, end = int(row["start_cycle"]), int(row["end_cycle"])
        if family == "AIV_COMBINE_BLOCK" and int(row["m_block"]) == 5:
            assert lane == "AIV1"
            tail[core].append((start, int(row.get("producer_end_cycle") or end), int(row["rows"])))
        elif family == "AIV_COMBINE_URMA_SEND" and lane == "AIV1":
            doorbells[core].append(end)
        elif family == "AIV_COMBINE_CQE_WAIT" and lane == "AIV1":
            cqe[core].append((start, end))
        elif family == "AIV_FINAL_REDUCE_POLL":
            polls[core, lane].append((start, end))
        elif family == "AIC_GMM2_ISSUE" and lane == "AIC":
            gmm2.append(end)
        elif family == "KERNEL_TIMING":
            kernel.append((start,end))
    rows_sent = sum(n for events in tail.values() for _,_,n in events)
    assert 0 < rows_sent <= int(bs) and gmm2 and len(kernel) == 96
    assert {core for core,lane in polls if lane == "AIV1"} == set(range(32))
    first = min(s for ev in tail.values() for s,_,_ in ev)
    last = max(e for ev in tail.values() for _,e,_ in ev)
    origin = min(s for s,_ in kernel)
    reduce_end = max(e for ev in polls.values() for _,e in ev)
    rank_events = dict(first_tail_mte_from_rank_start=first-origin, last_tail_mte_from_rank_start=last-origin,
                       tail_mte_window=last-first, last_gmm2_issue_to_first_tail_mte=first-max(gmm2),
                       last_tail_mte_to_last_reduce_poll_end=reduce_end-last)
    lanes = defaultdict(list)
    for events in tail.values():
        if len(events) > 1 and all(n == 1 for _,_,n in events):
            ordered = sorted(events)
            gaps = [b[0]-a[1] for a,b in zip(ordered,ordered[1:])]
            assert min(gaps) >= 0
            lanes["tail_same_core_row_gap"].extend(gaps)
    last_send = last
    if doorbells:
        final_doorbell = max(max(ev) for ev in doorbells.values())
        last_send = max(last, final_doorbell)
        rank_events["last_doorbell_minus_last_tail_mte"] = final_doorbell-last
        rank_events["last_doorbell_to_last_reduce_poll_end"] = reduce_end-final_doorbell
        for core in tail.keys() & doorbells.keys():
            bell = max(doorbells[core])
            tail_end = max(e for _,e,_ in tail[core])
            lanes["last_doorbell_minus_own_tail_mte"].append(bell-tail_end)
            final = [e for s,e in cqe[core] if s >= bell and any(a <= s <= e <= b for a,b in polls[core,"AIV1"])]
            if final:
                lanes["last_doorbell_to_observed_final_cqe"].append(max(final)-bell)
    kernel_end = max(e for _,e in kernel)
    rank_events["last_send_marker_from_rank_start"] = last_send-origin
    rank_events["last_send_marker_to_kernel_end"] = kernel_end-last_send
    rank_events["last_reduce_poll_end_to_kernel_end"] = kernel_end-reduce_end
    return dict(rows=rows_sent,rank_events=rank_events,lanes=lanes)


def node_timing(node, folders):
    result = {}
    for label, folder in folders.items():
        result[label] = {}
        for bs in (64,128):
            case, = Path(folder).glob(f"case*_bs{bs}_shared1")
            ranks = []
            for rank in range(node*8,node*8+8):
                path = case / f"rank{rank:04d}_timer.csv.gz"
                stream = gzip.open(path,"rt",newline="") if path.is_file() else path.with_suffix("").open(newline="")
                with stream:
                    ranks.append(rank_timing(csv.DictReader(stream),rank,bs))
            result[label][str(bs)] = ranks
    return result


def collect(directory, recover_completed=False):
    from last_block_transport import V0, ALL, SPLIT, BASE
    from last_block_v0_sentinel import RUN, SHA, NATIVE, chunks_by_route
    from native_receive_owners import wait_for_previous
    from native_saved_tail import read, distribution
    from reduce_stage_pairs import read_node
    task = "ep64-last-block-512-and-native-2900fc8"
    wait_for_previous(directory, task)
    root = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
    state_path = root / RUN / "state.json"
    if not state_path.is_file():
        return {"run":RUN,"benchmark_state_available":False,"trace_available":False}
    state = read(state_path)
    assert (state["base"],state["candidate"]) == (BASE,SHA)
    labels = (V0,ALL,SPLIT,"native-mte-512")
    present = [label for label in labels if all(bs in state.get("timer",{}).get(label,{}) for bs in ("64","128"))]
    if recover_completed:
        assert state["stage"] == "failed:comparison" and set(state["failures"]) == {"failed:latency-last-block-split"}
        assert set(present) == {V0, ALL, "native-mte-512"}
        labels = tuple(present)
    elif len(present) != len(labels):
        return dict(run=RUN,stage=state["stage"],trace_available=False,complete_timer_cases=present)
    route_counts = {bs:chunks_by_route(state,bs,[label for label in labels if label != "native-mte-512"])
                    for bs in ("64","128")}
    for label in labels:
        assert state["correctness"][label] == dict(reference="DeepEP + grouped GEMMs",ranks=64,routing="balanced",bs=[64,128])
    manifest = directory.parents[2] / task / "1" / "execution" / (RUN+".json")
    plan = read(manifest)
    assert (plan["run"],plan["candidate"],plan["control_build"]["revision"]) == (RUN,SHA,NATIVE)
    sys.argv = [sys.argv[0],"--args-file",str(manifest)]
    import resume
    folders = {label:resume.run_output+"/timer-"+label for label in labels}
    program = Path(__file__).read_text(encoding="utf-8")
    records = defaultdict(list)
    resume.client = None
    try:
        for node in range(8):
            command = shlex.join(["nice","-n","19",plan["python"],"-c",program,"--node",str(node),"--folders",json.dumps(folders)])
            part, = read_node(resume,node,command)
            for label in labels:
                for bs in ("64","128"):
                    ranks = part[label][bs]
                    assert len(ranks) == 8
                    for i,r in enumerate(ranks):
                        rank = 8*node+i
                        if label == "native-mte-512":
                            assert r["rows"] == int(bs) and "last_doorbell_minus_last_tail_mte" not in r["rank_events"]
                        else:
                            count = state["timer"][label][bs]["tail_routes"][str(rank)]["mte"]["5"]
                            assert r["rows"] == count and "last_doorbell_minus_last_tail_mte" in r["rank_events"]
                    records[label,bs].extend(ranks)
    finally:
        if resume.client is not None:
            resume.client.close()
    result = {}
    for (label,bs), ranks in records.items():
        assert len(ranks) == 64
        rank_fields = {k:distribution([r["rank_events"][k] for r in ranks]) for k in ranks[0]["rank_events"]}
        lane_values = defaultdict(list)
        for r in ranks:
            for key, values in r["lanes"].items():
                lane_values[key].extend(values)
        lanes = {k:distribution(v) for k,v in lane_values.items() if v}
        if "last_doorbell_minus_own_tail_mte" in lanes:
            gaps = lane_values["last_doorbell_minus_own_tail_mte"]
            lanes["lanes_with_final_doorbell_after_own_tail_mte"] = sum(v > 0 for v in gaps)
        result.setdefault(label,{})[bs] = dict(ranks=rank_fields,lanes=lanes)
    paired = {}
    for label in labels:
        if label == V0:
            continue
        paired[label] = {}
        for bs in ("64","128"):
            pairs = list(zip(records[label,bs], records[V0,bs]))
            fields = ("last_send_marker_from_rank_start","last_send_marker_to_kernel_end","last_reduce_poll_end_to_kernel_end")
            paired[label][bs] = {k:distribution([c["rank_events"][k]-v["rank_events"][k] for c,v in pairs])
                                 for k in fields}
    fleet = {label:{bs:{k:state["timer"][label][bs]["fleet"][k] for k in
                        ("nonself_payload_bytes","first_send_to_kernel_end_us","nonself_payload_GBs_per_rank")}
                    for bs in ("64","128")} for label in labels}
    result = dict(run=RUN,candidate=SHA,urma=BASE,native=NATIVE,trace_available=True,timer_cases=labels,
                  missing_timer_cases=[label for label in (V0,ALL,SPLIT,"native-mte-512") if label not in labels],
                  route_counts=route_counts,fleet=fleet,timing=result,same_rank_delta_vs_urma_us=paired)
    if recover_completed:
        import send_row_intervals
        script = Path(send_row_intervals.__file__).read_text(encoding="utf-8")
        native = "native-mte-512"
        result["native_sender"] = {}
        for bs in (64,128):
            nodes = []
            resume.client = None
            try:
                for node in range(8):
                    command = shlex.join(["nice","-n","19",plan["python"],"-c",script,str(node),
                                          json.dumps({native:folders[native]}),str(bs)])
                    row, = read_node(resume,node,command)
                    nodes.append(row)
            finally:
                if resume.client is not None:
                    resume.client.close()
            result["native_sender"][bs] = send_row_intervals.summarize(nodes,native,False,bs)
    return result


def final_block_report(directory):
    import native_domain_half
    import ready_tail_and_checkpoint as retry
    import send_row_intervals
    from last_block_v0_sentinel import RUN, SHA, NATIVE
    from native_saved_tail import BASE, distribution, read
    from reduce_stage_pairs import read_node
    label = retry.N
    roots = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
    original = directory.parents[2] / "ep64-last-block-512-and-native-2900fc8" / "1" / "execution"
    manifest = original / (RUN+".json")
    plan = read(manifest)
    state = read(roots / RUN / "state.json")
    assert (plan["run"],plan["candidate"],plan["control_build"]["revision"],plan["base"]) == (RUN,SHA,NATIVE,BASE)
    assert (state["candidate"],state["base"]) == (SHA,BASE)
    assert state["correctness"][label] == dict(ranks=64,bs=[64,128],reference="DeepEP + grouped GEMMs",routing="balanced")
    sys.argv = [sys.argv[0],"--args-file",str(manifest)]
    import resume
    folders = {label:resume.run_output+"/timer-"+label}
    script = Path(send_row_intervals.__file__).read_text(encoding="utf-8")
    records = defaultdict(list)
    resume.client = None
    try:
        for node in range(8):
            command = shlex.join(["nice","-n","19",plan["python"],"-c",script,str(node),json.dumps(folders),"--final-block"])
            data, = read_node(resume,node,command)
            for batch in ("64","128"):
                assert set(map(int,data[batch])) == set(range(node*8,node*8+8))
                records[batch].extend(data[batch].values())
    finally:
        if resume.client is not None:
            resume.client.close()
    result = dict(archive=RUN,native=NATIVE,urma=BASE,bs={},job_stages={})
    for batch,rows in records.items():
        metrics = {key:distribution([r["metrics"][key] for r in rows]) for key in rows[0]["metrics"]}
        leads = [v for row in rows for v in row["lane_leads"]]
        gaps = [v for row in rows for v in row["all_gaps"]]
        assert len(rows)==64 and len(leads)==2048 and len(gaps)==64*(int(batch)-32)
        result["bs"][batch] = dict(last_finishing_sender=metrics, all_lane_first_submits=distribution(leads),
                                   all_lane_inter_row_gaps=distribution(gaps))
    for run,sha in ((native_domain_half.RUN+"-retry-143",native_domain_half.SHA),(retry.RUN+"-with-split-retry",retry.PURE)):
        path = roots / run / "state.json"
        if path.is_file():
            live = read(path)
            assert (live["candidate"],live["base"]) == (sha,BASE)
            result["job_stages"][run] = dict(stage=live["stage"],latency_us=live["latency_us"])
        else:
            result["job_stages"][run] = dict(state_available=False)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file",type=Path)
    parser.add_argument("--node",type=int)
    parser.add_argument("--folders")
    args = parser.parse_args()
    if args.node is None:
        request = json.loads(args.args_file.read_text(encoding="utf-8-sig"))
        if request.get("final_block_senders") is True:
            out = final_block_report(args.args_file.parent)
        else:
            out = collect(args.args_file.parent, request.get("recover_completed") is True)
    else:
        out = node_timing(args.node,json.loads(args.folders))
    print(json.dumps(out,separators=(",",":")))
