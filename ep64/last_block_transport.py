"""Compare V0, last-block MTE, last-block split and native MTE at BS64 and BS128."""
import argparse
import json
from pathlib import Path

from native_receive_owners import wait_for_previous
from native_saved_tail import BASE, read
from native_send_lookahead import CONTROL, CONTROL_SHA, RUN as R28
from reduce_window import followup, make_screen, upstream_v0
from simd_bs64 import run_phase

RUN = "urma-last-block-176b6c9"
SHA = "176b6c9ead517f00ee8fb19b6980170e70b4bbef"
R30 = "native-gmm2-wave-ce6dcae-r30"
V0, ALL, SPLIT = "upstream-v0", "last-block-mte", "last-block-split"


def make_plan(cluster):
    plan, _, _ = make_screen(cluster)
    folder = "/tmp/dg-" + RUN
    base = upstream_v0(RUN)
    tail = dict(label=ALL, checkout=folder + "-src", cache=folder + "/jit-tail100", route=None,
                kernel_sha256="98bdc93e052f4eef7ab1530c774eec909b545348fb5e3354c3b3b31570621bef")
    split = dict(tail, label=SPLIT, cache=folder + "/jit-tail50")
    native = dict(label=CONTROL, checkout="/tmp/dg-" + R28 + "-simd-parent-src", route="native-mte",
                  cache=folder + "/jit-native", kernel_sha256="b62eccd696bcfeeb9fa4e8529a0fb2cc6677ba8809cb1108fda7016b44be6dcf")
    endpoints = [base, tail, split, native]
    plan["simd_headers"][tail["kernel_sha256"]] = plan["simd_headers"][base["kernel_sha256"]]
    plan["simd_headers"][native["kernel_sha256"]] = plan["simd_headers"][base["kernel_sha256"]]
    plan.update(run=RUN, candidate=SHA, source_dir=RUN+"-src", master_port=39151, bs=[64, 128],
                after_run=R28, after_terminal=["complete"], source_revision="5399f93694431c2b99134da0d16833573684810f",
                candidate_archive_sha256="59d6a3798ac2a21bd0c68d409c82e6b5d3d8c1dab6aa4ac8e6ad4a621c6edb54",
                last_block_mte_percent={V0: 0, ALL: 100, SPLIT: 50},
                comparison=[dict(endpoint, kind=kind) for kind in ("latency", "timer") for endpoint in endpoints])
    return plan, endpoints


def routes(state, bs):
    maps = {tag: state["timer"][tag][bs]["tail_routes"] for tag in (V0, ALL, SPLIT)}
    totals = {tag: dict(prefix_mte=0, prefix_urma=0, last_mte=0, last_urma=0, hardware_urma=0) for tag in maps}
    for tag, ranks in maps.items():
        assert set(ranks) == set(map(str, range(64)))
        for rank, row in ranks.items():
            dispatch = {int(k): v for k, v in row["dispatched"].items()}
            mte = {int(k): v for k, v in row["mte"].items()}
            assert dispatch == {block: int(bs) for block in range(6)}
            assert mte.keys() <= dispatch.keys() and all(0 <= mte.get(k, 0) <= v for k,v in dispatch.items())
            assert sum(dispatch.values()) == sum(mte.values()) + row["urma"]
            baseline = maps[V0][rank]["mte"]
            last = max(dispatch)
            assert all(mte.get(k, 0) == baseline.get(str(k), 0) for k in dispatch if k != last)
            last_mte = mte.get(last, 0)
            last_urma = dispatch[last] - last_mte
            v0_urma = dispatch[last] - baseline.get(str(last), 0)
            if tag == ALL:
                assert last_urma == 0
            if tag == SPLIT:
                assert 0 < last_urma < v0_urma
            sums = totals[tag]
            sums["last_mte"] += last_mte
            sums["last_urma"] += last_urma
            sums["hardware_urma"] += row["urma"]
            sums["prefix_urma"] += row["urma"] - last_urma
            sums["prefix_mte"] += sum(mte.values()) - last_mte
    return totals


def main(directory):
    wait_for_previous(directory, "ep64-" + R30)
    old = directory.parents[2] / ("ep64-" + R30) / "1" / "execution"
    cluster = read(old / (R30 + ".json"))
    assert (cluster["run"], cluster["candidate"], cluster["base"]) == (R30, "ce6dcae472c5c31da96e90d69d3acf17c9e73ba3", BASE)
    plan, endpoints = make_plan(cluster)
    result = compare(directory, plan, endpoints)
    print(json.dumps(dict(run=RUN, candidate=SHA, urma=BASE, native=CONTROL_SHA, bs=result), separators=(",", ":")))


def compare(directory, plan, endpoints, count_routes=routes):
    state = run_phase(plan, directory)
    reverse = followup(plan, "reverse", [dict(c, kind="latency", bs=[128,64]) for c in reversed(endpoints)], plan["master_port"] + 1)
    repeated = run_phase(reverse, directory)
    results = {}
    for bs in ("64", "128"):
        results[bs] = dict(rows=count_routes(state, bs), measurements={})
        for c in endpoints:
            tag = c["label"]
            for phase, sizes in ((state, [64,128]), (repeated, [128,64])):
                assert phase["correctness"][tag] == dict(reference="DeepEP + grouped GEMMs", ranks=64, bs=sizes, routing="balanced")
            fleet = state["timer"][tag][bs]["fleet"]
            assert fleet["byte_count_source"] == "expert_recv_count" and fleet["nonself_payload_bytes"] == int(bs)*3870720
            results[bs]["measurements"][tag] = dict(p50_p95_us=[phase["latency_us"][tag][bs] for phase in (state, repeated)],
                gain_vs_urma_p50_us=[round(phase["latency_us"][V0][bs]["p50"]-phase["latency_us"][tag][bs]["p50"],3)
                                     for phase in (state, repeated)],
                first_send_to_kernel_end_us=fleet["first_send_to_kernel_end_us"], GBs_per_rank=fleet["nonself_payload_GBs_per_rank"])
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    main(parser.parse_args().args_file.parent)
