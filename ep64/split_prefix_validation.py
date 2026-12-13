"""Compare split-row snapshots and qualify the bounded MTE2 load on EP64."""
import argparse
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

from last_block_transport import ALL, BASE, SPLIT, V0, compare
from last_block_v0_sentinel import RUN as PREVIOUS, SHA as PARENT, chunks_by_route
from native_receive_owners import wait_for_previous
from native_saved_tail import read
from reduce_stage_pairs import read_node
from reduce_window import followup

RUN = "urma-last-block-prefix-1d7210d"
SHA = "1d7210df91ee9bea1f0b2d1c4785b6a2d3076629"
HEADER = "c0cb2a15381ddbeef2ecba0c43b98664d6f2a97b1ed06496a6b7ddc56a0e1256"
ARCHIVE = "bf732debe0165fe55a37c0288dee3ca6104fc5efc99f3f184394641854661d18"


def make_plan(old):
    assert (old["run"], old["candidate"], old["base"]) == (PREVIOUS, PARENT, BASE)
    base, full, split, native = [dict(c) for c in old["comparison"] if c["kind"] == "latency"]
    assert [c["label"] for c in (base,full,split,native)] == [V0,ALL,SPLIT,"native-mte-512"]
    previous_split = dict(split,label="parent-split")
    folder = "/tmp/dg-" + RUN
    split.update(kernel_sha256=HEADER,checkout=folder+"-src",cache=folder+"/jit-split")
    endpoints = [base,full,split,native]
    diag = [dict(full,label="parent-full"), previous_split, split]
    cases = [dict(c,kind="check",bs=[64,128]) for c in diag]
    cases.append(dict(split,kind="check",label="split-bs128-first",bs=[128,64]))
    stock_check = dict(split,kind="check",label="stock-split",bs=[64,128])
    plan = dict(old, run=RUN, candidate=SHA, candidate_archive_sha256=ARCHIVE, source_dir=RUN+"-src",
                master_port=39301, comparison=[stock_check,*cases], after_run=PREVIOUS, source_revision=PARENT,
                reference_run=PREVIOUS, after_terminal=["failed:comparison"], stop_on_error=False,
                split_snapshot_cases=[c["label"] for c in cases])
    plan.pop("control_build",None)
    plan["simd_headers"] = dict(old["simd_headers"])
    plan["simd_headers"][HEADER] = old["simd_headers"][previous_split["kernel_sha256"]]
    plan["last_block_mte_percent"] = dict(old["last_block_mte_percent"],
                                         **{"parent-full":100,"parent-split":50,"split-bs128-first":50,"stock-split":50})
    return plan, endpoints


def summarize(rows):
    result = {}
    for bs in (64,128):
        chosen = [r for r in rows if r["bs"] == bs]
        if not chosen:
            continue
        ranks = {r["rank"] for r in chosen}
        assert len(ranks) == len(chosen)
        transport = {}
        replay = [0]*20
        for row in chosen:
            assert sum(v[0] for v in row["transport"].values()) == 6*bs
            for route,values in row["transport"].items():
                assert len(values) == 21 and all(0 <= n <= values[0] for n in values[1:])
                counter = transport.setdefault(route,[0]*21)
                for i,n in enumerate(values):
                    counter[i] += n
            assert len(row["replay_unequal"]) == 20
            for i,n in enumerate(row["replay_unequal"]):
                replay[i] += n
        result[bs] = dict(ranks=len(ranks),transport_rows_and_mismatches_by_chunk=transport,
                          output_replay_element_mismatches_by_chunk=replay)
    return result


def main(directory):
    root = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
    earlier = read(root / PREVIOUS / "state.json")
    assert earlier["candidate"] == PARENT and earlier["base"] == BASE
    fleet = {tag:{bs:{key:sample["fleet"][key] for key in
                      ("first_send_to_kernel_end_us","nonself_payload_bytes","nonself_payload_GBs_per_rank")}
                  for bs,sample in cases.items()} for tag,cases in earlier["timer"].items()}
    print(json.dumps(dict(previous=PREVIOUS,qualified_timer_fleet=fleet)),flush=True)
    wait_for_previous(directory, "ep64-native-domain-half-37673ef-r33")
    loc = directory.parents[2] / "ep64-last-block-512-and-native-2900fc8" / "1" / "execution"
    plan, endpoints = make_plan(read(loc / (PREVIOUS+".json")))
    manifest = directory / (RUN+".json")
    manifest.write_text(json.dumps(plan),encoding="utf-8")
    with (directory / (RUN+".log")).open("wb") as log:
        proc = subprocess.run([sys.executable,str(Path(__file__).with_name("resume.py")),"--args-file",str(manifest)],
                              stdout=log,stderr=subprocess.STDOUT)
    state = read(root / RUN / "state.json")
    assert (state["candidate"],state["base"]) == (SHA,BASE)
    assert state["stage"] in ("complete","failed:comparison"), state["stage"]
    assert (proc.returncode == 0) == (state["stage"] == "complete")
    labels = plan["split_snapshot_cases"]
    sys.argv = [sys.argv[0],"--args-file",str(manifest)]
    import resume
    reader = """import json,sys
from pathlib import Path
root=Path(sys.argv[1])
print(json.dumps({label:[json.loads(p.read_text()) for p in (root/('check-'+label)).glob('snapshot-bs*-rank*.json')] for label in sys.argv[2:]}))"""
    rows = {label:[] for label in labels}
    resume.client = None
    try:
        for node in range(8):
            command = shlex.join([plan["python"],"-c",reader,resume.run_output,*labels])
            part, = read_node(resume,node,command)
            for label in labels:
                assert all(r["rank"]//8 == node for r in part[label])
                rows[label].extend(part[label])
    finally:
        if resume.client is not None:
            resume.client.close()
    checks = state["correctness"]
    diagnostic = dict(run=RUN,candidate=SHA,parent=PARENT,failed_cases=list(state.get("failures",{})),
                      reference_checks=checks,snapshots={k:summarize(v) for k,v in rows.items()})
    print(json.dumps(diagnostic,separators=(",",":")),flush=True)
    if "stock-split" not in checks:
        return
    assert checks["stock-split"] == dict(reference="DeepEP + grouped GEMMs",ranks=64,routing="balanced",bs=[64,128])
    cases = [dict(c,kind=kind) for kind in ("latency","timer") for c in endpoints]
    timed = followup(plan,"paired",cases,39303)
    timed.update(built_stage=state["stage"],after_terminal=[state["stage"]],split_snapshot_cases=[])
    results = compare(directory,timed,endpoints,chunks_by_route)
    print(json.dumps(dict(run=timed["run"],candidate=SHA,urma=BASE,bs=results),separators=(",",":")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file",type=Path,required=True)
    main(parser.parse_args().args_file.parent)
