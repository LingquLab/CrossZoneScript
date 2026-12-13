"""Measure BS128 rank-staggered sends and recover the aligned comparisons by batch size."""
import argparse
import json
import os
import re
import shlex
import sys
import time
from pathlib import Path

import ready_tail_and_checkpoint as tail
import split_prefix_validation as split
from last_block_v0_sentinel import chunks_by_route
from native_saved_tail import distribution, read
from reduce_window import followup
from r33_failed_workers import sample_log

SHA = "d538e5f777992dfbf680a2909f709d3e0230d94f"
RUN = "native-rank-row-order-d538e5f-r36"
LABEL = "rank-staggered-native-mte"
HEADER = "80ea755b4c710fca0735eb74110267410532d613d94e77db94b8d7e955c68952"
ARCHIVE = "2cc654c4bc59392337910ba7855f2e3c30030cbbd5896180d24fb7a63b09b1a9"


def make_plan(old):
    assert (old["run"],old["candidate"],old["control_build"]["revision"],old["base"],old["aligned_split_revision"]) == (
        tail.RUN+"-with-split-retry",tail.PURE,tail.MIXED,tail.BASE,split.SHA)
    endpoints = {c["label"]:c for c in old["comparison"] if c["kind"] == "latency"}
    assert set(endpoints) == {tail.V0,tail.N,tail.P,tail.M,tail.ALL,tail.SPLIT}
    parent = endpoints[tail.N]
    endpoints[LABEL] = dict(parent, label=LABEL, checkout="/tmp/dg-"+RUN+"-src",
                            cache="/tmp/dg-"+RUN+"/jit-order", kernel_sha256=HEADER)
    config = dict(old,run=RUN,candidate=SHA,candidate_archive_sha256=ARCHIVE,
                  after_run=old["run"],reference_run=old["run"],source_revision=tail.PURE,
                  after_terminal=["failed:comparison"],source_dir=RUN+"-src",master_port=39441,
                  simd_headers={**old["simd_headers"],HEADER:old["simd_headers"][parent["kernel_sha256"]]})
    for key in ("control_build","built_run","built_stage","stop_after_failed_cases"):
        config.pop(key,None)
    assert config["check_before_timing"] and config["stop_on_error"] is False
    return config,endpoints


def cases_for(endpoints,batch):
    labels = [LABEL,tail.N,tail.V0,tail.SPLIT,tail.ALL,tail.P,tail.M] if batch == 128 else [
        tail.SPLIT,tail.V0,tail.ALL,tail.N,tail.P,tail.M]
    return [dict(endpoints[label],kind=kind,bs=[batch]) for kind in ("latency","timer") for label in labels]


def record(plan,state,batch):
    info = tail.report(state,[batch])
    info.update(run=plan["run"],bs=batch,timer={},workers={},reference=state["correctness"])
    roots = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
    b = str(batch)
    for label,sizes in state["timer"].items():
        f = sizes[b]["fleet"]
        assert (f["byte_count_source"],f["nonself_payload_bytes"]) == ("expert_recv_count",batch*3870720)
        if label in (LABEL,tail.N,tail.P):
            assert f["mte_rows"] == f["payload_rows"] == batch*384
        info["timer"][label] = {k:f[k] for k in ("first_send_to_kernel_end_us","nonself_payload_GBs_per_rank")}
    if tail.V0 in state["timer"]:
        tags = [k for k in (tail.V0,tail.ALL,tail.SPLIT) if k in state["timer"]]
        info["last_block_512B_units"] = chunks_by_route(state,b,tags)
    for key,workers in state.get("failures",{}).items():
        grouped = {}
        for w in workers:
            path = roots/plan["run"]/(key.removeprefix("failed:")+"-"+str(w["node"])+".log")
            log = sample_log(path)
            sig = dict(rc=w["rc"],phase=log.get("phase",{}).get("phase"),signals=log.get("signals",[]),
                       diagnostics=log.get("diagnostics",[])[:1])
            grouped.setdefault(json.dumps(sig,sort_keys=True),[]).append(w["node"])
        info["workers"][key] = [dict(nodes=nodes,**json.loads(sig)) for sig,nodes in grouped.items()]
    print(json.dumps(info,separators=(",",":")),flush=True)
    return info


def sender_times(directory,plan,state):
    import send_row_intervals
    from reduce_stage_pairs import read_node
    program = Path(send_row_intervals.__file__).read_text(encoding="utf-8")
    sys.argv = [sys.argv[0],"--args-file",str(directory/(plan["run"]+".json"))]
    import resume
    result = {}
    by_rank = {}
    resume.client = None
    try:
        for label in (LABEL,tail.N):
            if label not in state["timer"]:
                continue
            folder = json.dumps({label:resume.run_output+"/timer-"+label})
            ranks = []
            for node in range(8):
                command = shlex.join(["nice","-n","19",plan["python"],"-c",program,str(node),folder,"--final-block","128"])
                part, = read_node(resume,node,command)
                assert set(map(int,part["128"])) == set(range(8*node,8*node+8))
                ranks.extend(part["128"][str(i)] for i in range(8*node,8*node+8))
            by_rank[label] = ranks
            result[label] = {k:distribution([r["metrics"][k] for r in ranks]) for k in
                             ("rank_span","submits","inter_row","previous_block_remaining","after_previous_to_first",
                              "submit_1","submit_2","submit_3","submit_4","longest_submit")}
            result[label]["longest_by_submit_position"] = [
                sum(r["longest_positions"] == [i] for r in ranks) for i in range(1,5)]
            result[label]["longest_tied"] = sum(len(r["longest_positions"]) > 1 for r in ranks)
    finally:
        if resume.client is not None:
            resume.client.close()
    if LABEL in by_rank and tail.N in by_rank:
        pairs = list(zip(by_rank[LABEL],by_rank[tail.N]))
        result["paired_rank_delta_us"] = {key:distribution([a["metrics"][key]-b["metrics"][key] for a,b in pairs])
                                          for key in ("rank_span","submits","inter_row","longest_submit")}
        result["ranks_with_same_last_core"] = sum(a["last_core"]==b["last_core"] for a,b in pairs)
    return result


def watch_senders(directory):
    roots = Path(os.environ["LOCALAPPDATA"])/"MegaMoEBridge"/"runs"
    original = directory.parents[2]/("ep64-"+RUN)/"1"/"execution"
    plan = read(original/(RUN+".json"))
    assert (plan["run"],plan["candidate"],plan["base"],plan["aligned_split_revision"]) == (RUN,SHA,tail.BASE,split.SHA)
    deadline = time.monotonic()+1800
    while True:
        state = read(roots/RUN/"state.json")
        assert (state["candidate"],state["base"]) == (SHA,tail.BASE)
        done = all(k in state["timer"] or any("failed:"+kind+"-"+k in state.get("failures",{})
                   for kind in ("latency","timer")) for k in (LABEL,tail.N))
        if done or state["stage"] in ("complete","failed:comparison") or time.monotonic()>=deadline:
            break
        time.sleep(10)
    result = dict(run=RUN,candidate=SHA,urma=tail.BASE,split=split.SHA)
    if any(k in state["timer"] for k in (LABEL,tail.N)):
        result["bs128_final_senders"] = sender_times(original,plan,state)
    for batch,suffix in ((128,""),(64,"-bs64")):
        path=roots/(RUN+suffix)/"state.json"
        if path.is_file():
            live=read(path)
            assert (live["candidate"],live["base"]) == (SHA,tail.BASE)
            result[str(batch)] = tail.report(live,[batch])
    return result


def recover_parent_and_workers(directory):
    from last_block_v0_sentinel import RUN as archive, SHA as archive_sha, NATIVE
    from reduce_stage_pairs import read_node
    roots = Path(os.environ["LOCALAPPDATA"])/"MegaMoEBridge"/"runs"
    tasks = directory.parents[2]
    previous = tasks/"ep64-last-block-512-and-native-2900fc8"/"1"/"execution"
    plan = read(previous/(archive+".json"))
    base_state = read(roots/archive/"state.json")
    assert (plan["run"],plan["candidate"],plan["control_build"]["revision"],plan["base"]) == (archive,archive_sha,NATIVE,tail.BASE)
    assert (base_state["candidate"],base_state["base"]) == (archive_sha,tail.BASE)
    assert base_state["correctness"][tail.N] == dict(reference="DeepEP + grouped GEMMs",ranks=64,bs=[64,128],routing="balanced")
    report = dict(parent_trace_archive=archive,parent=NATIVE,parent_bs128=sender_times(previous,plan,base_state)[tail.N])
    current = read(tasks/("ep64-"+RUN)/"1"/"execution"/(RUN+".json"))
    assert (current["candidate"],current["base"],current["aligned_split_revision"]) == (SHA,tail.BASE,split.SHA)
    assert all(current[k]==plan[k] for k in ("nodes","container","python"))
    state = read(roots/RUN/"state.json")
    assert (state["candidate"],state["base"]) == (SHA,tail.BASE)
    cases = {case["kind"]+"-"+case["label"] for case in current["comparison"]}
    failed = {k.removeprefix("failed:"):v for k,v in state.get("failures",{}).items()}
    assert failed.keys() <= cases and {"timer-"+LABEL,"timer-"+tail.N} <= failed.keys()
    # Read only terminal case directories. The outer job can still be collecting the other routes.
    probe = """import json,sys
from pathlib import Path
node=int(sys.argv[1])
root=Path(sys.argv[2])
out={}
for tag in sys.argv[3:]:
    files=set()
    for folder in (root/tag).glob('case*_bs128_shared1'):
        files.update(p.name.removesuffix('.gz') for p in folder.glob('rank*') if p.is_file() and p.stat().st_size)
    out[tag]={kind:sum(f'rank{r:04d}_{kind}' in files for r in range(8*node,8*node+8)) for kind in ('timer.csv','timer.json','msprof.csv','clock_samples.json')}
print(json.dumps(out))"""
    import resume
    samples = {}
    resume.client = None
    try:
        for node in range(8):
            command = shlex.join(["nice","-n","19",plan["python"],"-c",probe,str(node),"/tmp/dg-"+RUN,*sorted(failed)])
            try:
                samples[node], = read_node(resume,node,command)
            except (OSError,EOFError,RuntimeError) as exc:
                samples[node] = {tag:{"read_error":type(exc).__name__} for tag in failed}
    finally:
        if resume.client is not None:
            resume.client.close()
    report.update(run=RUN,candidate=SHA,workers={},bs128=tail.report(state,[128]),rank_files={})
    for tag,workers in failed.items():
        report["rank_files"][tag] = {node:samples[node][tag] for node in samples}
        groups = {}
        for w in workers:
            node=w["node"]
            path=roots/RUN/(tag+"-"+str(node)+".log")
            log=sample_log(path)
            text=""
            if path.is_file():
                with path.open("rb") as stream:
                    stream.seek(max(0,path.stat().st_size-8192))
                    text=stream.read().decode("utf-8",errors="replace")
            group = dict(rc=w["rc"],phase=log.get("phase",{}),signals=log.get("signals",[]),codes=log.get("codes",[]),
                         diagnostics=log.get("diagnostics",[]),
                         container_query_rc=re.findall(r"(?m)^container_event_query_rc=(\d+)\s*$",text),
                         container_events=re.findall(r"(?m)^container_event=(kill|stop|die|oom|restart) signal=(\w*) exit=(\d*)\s*$",text)[:8])
            groups.setdefault(json.dumps(group,sort_keys=True),[]).append(node)
        report["workers"][tag]=[dict(nodes=nodes,**json.loads(key)) for key,nodes in groups.items()]
    path=roots/(RUN+"-bs64")/"state.json"
    if path.is_file():
        small=read(path)
        assert (small["candidate"],small["base"])==(SHA,tail.BASE)
        report["bs64"]=tail.report(small,[64])
    return report


def main(directory):
    previous = "ep64-r34-r35-and-fixed-split-after-r33"
    loc = directory.parents[2]/previous/"1"/"execution"
    assert read(loc/"execution.json")["status"] == "EXITED"
    old = read(loc/(tail.RUN+"-with-split-retry.json"))
    plan,endpoints = make_plan(old)
    plan.update(bs=[128],comparison=cases_for(endpoints,128))
    first = tail.measure(directory,plan)
    summaries = [record(plan,first,128)]
    def phase(name,cases,port,batch):
        conf = followup(plan,name,cases,port)
        conf.update(bs=[batch],built_stage=first["stage"],after_terminal=[first["stage"]])
        result = tail.measure(directory,conf)
        summaries.append(record(conf,result,batch))
        return result
    small = phase("bs64",cases_for(endpoints,64),39442,64)
    for batch,forward,port in ((128,first,39443),(64,small,39444)):
        labels = [c["label"] for c in cases_for(endpoints,batch) if c["kind"]=="latency" and c["label"] in forward["latency_us"]]
        if tail.V0 in labels and len(labels)>1:
            phase("reverse-"+str(batch),[dict(endpoints[k],kind="latency",bs=[batch]) for k in reversed(labels)],port,batch)
    if LABEL in first["latency_us"]:
        phase("skew",[dict(endpoints[k],kind="check",routing="skew",bs=[128]) for k in (tail.N,LABEL)],39445,128)
    if first["timer"]:
        print(json.dumps(dict(run=RUN,bs128_final_senders=sender_times(directory,plan,first))),flush=True)
    failed = {s["run"]:s["failed"] for s in summaries if s["failed"]}
    if failed:
        print(json.dumps(dict(candidate=SHA,failed=failed,archives=[s["run"] for s in summaries])),file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--args-file",type=Path,required=True)
    args = p.parse_args()
    request = read(args.args_file)
    if request.get("recover_parent_and_workers") is True:
        print(json.dumps(recover_parent_and_workers(args.args_file.parent),separators=(",",":")))
    elif request.get("watch_senders") is True:
        print(json.dumps(watch_senders(args.args_file.parent),separators=(",",":")))
    else:
        main(args.args_file.parent)
