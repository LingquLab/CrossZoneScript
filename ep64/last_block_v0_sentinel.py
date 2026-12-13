"""Compare URMA, native MTE and both last-block policies on 512-byte chunks."""
import argparse
import json
from pathlib import Path

import last_block_transport as original
from native_receive_owners import qualify, wait_for_previous
from native_saved_tail import BASE, read
from reduce_window import followup
from simd_bs64 import run_phase

RUN = "urma-last-block-512-2900fc8"
SHA = "2900fc8c59d455141f4555637adda5ec56906455"
NATIVE = "539cf840f2f70f21a5c25cb1cec86b97ff6ed62d"


def make_plan(cluster):
    plan, (base, full, split, native) = original.make_plan(cluster)
    folder = "/tmp/dg-" + RUN
    base = dict(base, cache=folder+"/jit-v0")
    full = dict(full, checkout=folder+"-src", cache=folder+"/jit-full", kernel_sha256="b969f84aaef182599052ed9128c0d1196d99c42a24565d9c93715aca60207206")
    split = dict(full, label=original.SPLIT, cache=folder+"/jit-split")
    native = dict(native, label="native-mte-512", checkout=folder+"-control-src", cache=folder+"/jit-native",
                  kernel_sha256="285ce9bc5d43ee2dcfe2aa717db9b665150149eb64ee75dbf2a9f5fb766b864a")
    endpoints = [base, full, split, native]
    for c in endpoints:
        plan["simd_headers"][c["kernel_sha256"]] = plan["simd_headers"][base["kernel_sha256"]]
    plan.update(run=RUN, candidate=SHA, source_dir=RUN+"-src", master_port=39241,
                candidate_archive_sha256="b0a7adc719e0bb43b1ae7d5cb27a9219ff0aae99454513785d39d9e64830c62e",
                control_build=dict(revision=NATIVE, archive_sha256="f96855747e4068783bc093840a1a33db1e085e640fa1fd84ee8b0ddda6707a9b"),
                comparison=[dict(c, kind=kind) for kind in ("latency","timer") for c in endpoints])
    return plan, endpoints


def chunks_by_route(state, bs, tags=(original.V0, original.ALL, original.SPLIT)):
    size = int(bs)
    block_ids = set(map(str, range(6)))
    cases = {tag: state["timer"][tag][bs]["tail_routes"] for tag in tags}
    results = {}
    for tag, ranks in cases.items():
        assert set(ranks) == set(map(str, range(64)))
        sums = dict(tail_mte_512B=0, tail_urma_512B=0, tail_rows_on_both=0, hardware_urma_writes=0)
        for rank, sample in ranks.items():
            assert sample["dispatched"] == dict.fromkeys(block_ids, size)
            ref = cases[original.V0][rank]
            assert set(sample["mte"]) <= block_ids and all(0 <= v <= size for v in sample["mte"].values())
            assert all(sample["mte"].get(str(b),0) == ref["mte"].get(str(b),0) for b in range(5))
            prefix_writes = sum(size - ref["mte"].get(str(b),0) for b in range(5))
            peer_rows = size - ref["mte"].get("5",0)
            tail_writes = sample["urma"] - prefix_writes
            touched = sample["mte"].get("5",0)
            both = touched + tail_writes - size
            assert 0 < peer_rows < size
            expected = {original.V0:(size-peer_rows,peer_rows,0), original.ALL:(size,0,0), original.SPLIT:(size,peer_rows,peer_rows)}
            assert (touched,tail_writes,both) == expected[tag]
            sums["tail_mte_512B"] += 20*touched - 10*both
            sums["tail_urma_512B"] += 20*tail_writes - 10*both
            sums["tail_rows_on_both"] += both
            sums["hardware_urma_writes"] += sample["urma"]
        assert sums["tail_mte_512B"] + sums["tail_urma_512B"] == 64*size*20
        results[tag] = sums
    return results


def main(directory):
    wait_for_previous(directory, "ep64-native-gmm1-tail-0ccc470-r32")
    location = directory.parents[2] / "ep64-last-block-mte-and-split-176b6c9" / "1" / "execution"
    cluster = read(location / (original.RUN+".json"))
    assert (cluster["candidate"], cluster["base"]) == (original.SHA, BASE)
    plan, endpoints = make_plan(cluster)
    results = original.compare(directory, plan, endpoints, chunks_by_route)
    print(json.dumps(dict(run=RUN, candidate=SHA, native=NATIVE, urma=BASE, bs=results), separators=(",", ":")), flush=True)
    base, _, _, native = endpoints
    def measure(name, cases):
        phase = followup(plan, "native-"+name, cases, plan["master_port"]+{"reverse":2,"outer":3,"skew":4}[name])
        return run_phase(phase, directory)
    gains = results["64"]["measurements"][native["label"]]["gain_vs_urma_p50_us"]
    qualified = qualify(min(gains), base, native, measure)
    if qualified:
        print(json.dumps(dict(native=NATIVE, qualification=qualified), separators=(",", ":")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    main(parser.parse_args().args_file.parent)
