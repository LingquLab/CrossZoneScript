"""Rerun EP32 dual landing and compare all measured RDMA sender spans."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shlex

import benchmark
import retest_two_groups

DUAL = "9d0d69bfaee6e957a4913be3fdabf9ace5cf9f4e"
SINGLE = "cdeffb1ded6f98ed9eff46f6c66259ba8e9e1ad6"
HOSTS = ("90.90.93.83", "90.90.93.86")

READ_TIMINGS = r"""
import json
import re
import struct
import sys
from pathlib import Path

revision, bs, first, route_hash, name, policy_arg, ordered_arg, offload_arg = sys.argv[1:]
bs, first = int(bs), int(first)
policy = json.loads(policy_arg)
ordered_landing = json.loads(ordered_arg)
offloaded = json.loads(offload_arg)
sender_cores = list(range(16)) + (list(range(28, 40)) if offloaded else [])
root = Path('/root/ubx-replicate4-rdma-two-groups-bs32-' + revision[:7])
prefix = f'full-bs{bs}-f50'
runs = [root / name] if name != '-' else sorted(root.glob(prefix + '*'))
for output in reversed(runs):
    if not re.fullmatch(prefix + r'(?:-[a-z0-9-]+)?', output.name):
        continue
    receipt_path = output / 'host-result.json'
    if not receipt_path.is_file():
        continue
    receipt = json.loads(receipt_path.read_text())
    if (receipt.get('revision'), receipt.get('warmup'), receipt.get('measured'),
            receipt.get('profile_mode'), receipt.get('passed')) != (revision, 10, 50, 'full', True):
        continue
    sample = output / f'rank{first}' / 'rounds.jsonl'
    row = json.loads(sample.open().readline())
    if row.get('route_sha256') == route_hash:
        break
else:
    raise RuntimeError('No matching saved full-profile run')

def expected_batches(directory, rank):
    # Rebuild first-round packets from this rank's slice of the verified route fixture.
    with (directory / 'expert_ids.bin').open('rb') as routes:
        routes.seek(rank * bs * 8 * 4)
        experts = struct.unpack(f'<{bs * 8}I', routes.read(bs * 8 * 4))
    hits = []
    for start in range(0, len(experts), 8):
        mask = 0
        for expert in experts[start:start + 8]:
            group = expert // 96
            if group < 4 and group // 2 != rank // 16:
                mask |= 1 << (group % 2)
        hits.append(mask)
    direct = hits.copy()
    home_bit = 1 << (rank % 16 // 8)
    eligible = ([], [])
    token = 0
    while token < bs:
        mask = hits[token]
        length = 1 + (mask != 0 and token + 1 < bs and hits[token + 1] == mask)
        if mask == 3:
            eligible[length - 1].append(token)
        token += length
    paired_both = len(eligible[1])
    paired_single = 0
    for length, heads in enumerate(eligible, 1):
        percent = policy[length - 1]
        if ordered_landing:
            selected = heads[:len(heads) * (100 - percent) // 100]
        else:
            selected = []
            for head in heads:
                salt = rank * 128 + head
                bucket = ((salt ^ (salt >> 7)) * 0x9e3779b9) & 0xffffffff
                if (bucket ^ (bucket >> 16)) % 100 >= percent:
                    selected.append(head)
        if length == 2:
            paired_single = len(selected)
        for head in selected:
            direct[head:head + length] = [home_bit] * length
    mirrors = [a != b for a, b in zip(hits, direct)]
    batches = []
    forwarding = []
    forward_slots = set()
    for bit in (1, 2):
        packets = []
        token = 0
        while token < bs:
            if not direct[token] & bit:
                token += 1
                continue
            length = 1 + (token + 1 < bs and bool(direct[token + 1] & bit))
            forward = bit == home_bit and any(mirrors[token:token + length])
            if forward:
                forward_slots.update(token + slot for slot in range(length))
            if offloaded and forward:
                forwarding.append(length)
            else:
                packets.append((length, forward))
            token += length
        width, remainder = divmod(len(packets), 8)
        for owner in range(8):
            start = owner * width + min(owner, remainder)
            part = packets[start:start + width + (owner < remainder)]
            first = [length for length, mirror in part if mirror]
            second = [length for length, mirror in part if not mirror]
            batches.append([(len(batch), sum(batch)) for batch in (first, second) if batch])
    if offloaded:
        width, remainder = divmod(len(forwarding), 12)
        for owner in range(12):
            start = owner * width + min(owner, remainder)
            part = forwarding[start:start + width + (owner < remainder)]
            batches.append([(len(part), sum(part))] if part else [])
    return batches, (paired_both, paired_single, sum(mirrors)), forward_slots


metrics = {key: [[] for _ in range(50)] for key in (
    'planning', 'relay_planning', 'wqe_metadata', 'submit', 'cq_wait', 'doorbell_to_cq', 'rank_span',
        'entry_first_doorbell', 'entry_last_doorbell', 'split_entry_first_doorbell', 'split_doorbell_gap',
    'forward_planning', 'forward_submit', 'forward_first_doorbell', 'forward_first_relay_load',
    'forward_first_relay_load_rank_entry')}
tokens = 0
landing_counts = [0, 0, 0]
verified_priority_batches = 0
verified_forward_batches = 0
forward_wqes = 0
event_ids = {12, 13, 34, 35, 38, 39, 108, 115, 116}
for rank in range(first, first + 16):
    directory = output / f'rank{rank}'
    if policy is not None:
        batches, ranks_counts, _ = expected_batches(directory, rank)
        assert len(batches) == len(sender_cores)
        expected = dict(zip(sender_cores, batches))
        landing_counts = [a + b for a, b in zip(landing_counts, ranks_counts)]
        if offloaded:
            forward_wqes += sum(count for core in sender_cores[16:] for count, _ in expected[core])
    if offloaded:
        _, _, source_slots = expected_batches(directory, rank ^ 16)
        incoming = {slot + (rank % 16 // 8) * bs for slot in source_slots}
    queues = json.loads((directory / 'rdma-queues.json').read_text())
    assert [q['sender_core'] for q in queues] == sender_cores
    assert all(q['error'] == 0 and q['producer'] == q['completed'] for q in queues)
    for q in queues:
        if 'payload_tokens' in q:
            tokens += q['payload_tokens']
        else:
            assert q['producer'] % 2 == 0
            tokens += q['producer'] // 2
    rows = (directory / 'rounds.jsonl').read_text().splitlines()
    assert len(rows) == 60
    with (directory / 'events.bin').open('rb') as raw:
        for i, text in enumerate(rows[10:]):
            row = json.loads(text)
            assert (row['rank'], row['bs'], row['round'], row['route_sha256'], row['tick_hz']) == (
                rank, bs, i + 10, route_hash, 1000000000)
            cores = row['cores']
            assert [c['core'] for c in cores] == list(range(56))
            rank_entry = min(c['profile']['start'] for c in cores)
            metrics['rank_span'][i].append(max(c['profile']['end'] for c in cores) - rank_entry)
            forward_loads = []
            for core in cores[16:40]:
                raw.seek(core['event_offset'])
                count = core['profile']['count']
                data = raw.read(count * 16)
                assert len(data) == count * 16
                plan = [stamp for packed, stamp in struct.iter_unpack('<QQ', data)
                        if packed & 0xffff in (12, 13)]
                assert len(plan) == 2 and plan[0] <= plan[1]
                metrics['relay_planning'][i].append(plan[1] - plan[0])
                if offloaded and incoming:
                    decoded = list(struct.iter_unpack('<QQ', data))
                    watch = next((stamp for packed, stamp in decoded if packed & 0xffff == 1004), None)
                    if watch is not None:
                        arrival = next((stamp for packed, stamp in decoded if packed & 0xffff == 62
                                        and (packed >> 16) & 0xffff in incoming and stamp >= watch), None)
                        if arrival is not None:
                            forward_loads.append((arrival, watch))
            if forward_loads:
                arrival, watch = min(forward_loads)
                metrics['forward_first_relay_load'][i].append(arrival - watch)
                metrics['forward_first_relay_load_rank_entry'][i].append(arrival - rank_entry)
            forward_doorbells = []
            for core_id in sender_cores:
                core = cores[core_id]
                raw.seek(core['event_offset'])
                count = core['profile']['count']
                raw_events = raw.read(count * 16)
                assert len(raw_events) == count * 16
                events = {}
                doorbells = []
                batches = []
                for packed, stamp in struct.iter_unpack('<QQ', raw_events):
                    event = packed & 0xffff
                    if event == 108:
                        doorbells.append(stamp)
                    if event == 114 and policy is not None:
                        batches.append(((packed >> 16) & 0xffff, (packed >> 32) & 0xff))
                    if event in event_ids or (core_id >= 28 and event in (1552, 1553, 1554, 1555)):
                        # 同核随后接收机内数据，接收规划复用 12/13。取首次发送规划。
                        events.setdefault(event, stamp)
                if policy is not None:
                    assert batches == expected[core['core']] and len(doorbells) == len(batches), (
                        rank, i + 10, core['core'], batches, expected[core['core']], len(doorbells))
                    verified_priority_batches += len(batches) == 2
                if core_id >= 28:
                    assert 1552 in events and events[1552] <= events[1553]
                    metrics['forward_planning'][i].append(events[1553] - events[1552])
                    if doorbells:
                        assert len(doorbells) == 1
                        assert events[1553] <= events[1554] <= doorbells[0] <= events[1555]
                        metrics['forward_submit'][i].append(events[1555] - events[1554])
                        forward_doorbells.append(doorbells[0] - rank_entry)
                        verified_forward_batches += 1
                    else:
                        assert 1554 not in events and 1555 not in events
                    continue
                assert events[12] <= events[13]
                metrics['planning'][i].append(events[13] - events[12])
                if 34 not in events:
                    assert set(events) == {12, 13}
                    continue
                assert set(events) == event_ids
                assert events[13] <= events[34] <= events[115] <= events[116] <= events[108]
                assert 1 <= len(doorbells) <= 2
                assert events[108] == doorbells[0] <= doorbells[-1] <= events[35] <= events[38] <= events[39]
                entry = core['profile']['start']
                metrics['entry_first_doorbell'][i].append(doorbells[0] - entry)
                metrics['entry_last_doorbell'][i].append(doorbells[-1] - entry)
                if len(doorbells) == 2:
                    metrics['split_entry_first_doorbell'][i].append(doorbells[0] - entry)
                    metrics['split_doorbell_gap'][i].append(doorbells[-1] - doorbells[0])
                metrics['wqe_metadata'][i].append(events[116] - events[115])
                metrics['submit'][i].append(events[35] - events[34])
                metrics['cq_wait'][i].append(events[39] - events[38])
                metrics['doorbell_to_cq'][i].append(events[39] - events[108])
            if forward_doorbells:
                metrics['forward_first_doorbell'][i].append(min(forward_doorbells))
            if offloaded and incoming:
                assert forward_loads, (rank, i)
assert tokens % 60 == 0
print(json.dumps(dict(run=output.name, tokens=tokens // 60, metrics=metrics,
    landing_counts=landing_counts, verified_priority_batches=verified_priority_batches,
    verified_forward_batches=verified_forward_batches, forward_wqes=forward_wqes), separators=(',', ':')))
"""


def sender_stats(pool, revision, bs, route_hash, run_name, verify_landing=None, ordered_landing=False, offloaded=False):
    def read(index):
        command = shlex.join(["python3", "-", revision, str(bs), str(index * 16), route_hash, run_name,
                              json.dumps(verify_landing, separators=(',', ':')), json.dumps(ordered_landing),
                              json.dumps(offloaded)])
        return json.loads(benchmark.ssh(HOSTS[index], command, payload=READ_TIMINGS.encode(),
                                        timeout=180, stage=f"BS{bs} send timing"))

    halves = list(pool.map(read, range(2)))
    assert halves[0]["run"] == halves[1]["run"]
    result = {"run": halves[0]["run"], "tokens_per_host": [host["tokens"] for host in halves]}
    if verify_landing is not None:
        result["landing_counts"] = [sum(values) for values in zip(*(host["landing_counts"] for host in halves))]
        result["verified_priority_batches"] = sum(host["verified_priority_batches"] for host in halves)
    if offloaded:
        for key in ('verified_forward_batches', 'forward_wqes'):
            result[key] = sum(host[key] for host in halves)
    for metric in halves[0]["metrics"]:
        rounds = [a + b for a, b in zip(*(host["metrics"][metric] for host in halves))]
        rounds = [samples for samples in rounds if samples]
        if not rounds:
            continue
        result[metric] = {
            "all": benchmark.timings([ns / 1000 for samples in rounds for ns in samples]),
            "round_max": benchmark.timings([max(samples) / 1000 for samples in rounds]),
        }
    return result


def compact(item):
    result = {"tokens_per_host": item["tokens_per_host"]}
    for metric in ("submit", "cq_wait", "doorbell_to_cq", "rank_span"):
        stats = item[metric]["round_max"]
        result[metric] = [round(stats[key], 3) for key in ("mean_us", "p95_us", "max_us")]
    return result


def main(args):
    destination = Path(args["destination"])
    assert destination.is_absolute()
    destination.mkdir(parents=True, exist_ok=True)
    results = []
    with ThreadPoolExecutor(2) as pool:
        for bs in args["batch_sizes"]:
            run_name = f"full-bs{bs}-f50-dual-send-timing-01"
            summary = retest_two_groups.main(dict(
                args, revision=DUAL, bs=bs, run_name=run_name, hosts=HOSTS,
                destination=str(destination), verify_trace_identity=False, idle_wait=120,
                output_layout="receiver_global_expert_order_v1",
            ))
            route_hash = summary["route_sha256"]
            dual = sender_stats(pool, DUAL, bs, route_hash, run_name)
            single = sender_stats(pool, SINGLE, bs, route_hash, "-")
            full_report = {"bs": bs, "route_sha256": route_hash, "dual": dual, "single": single}
            path = Path(summary["local_results"]) / "rdma-send-comparison.json"
            path.write_text(json.dumps(full_report, indent=2) + "\n", encoding="utf-8")
            results.append(dict(bs=bs, dual=compact(dual), single=compact(single),
                                trace_count=summary["trace_count"], results=str(path.parent)))
    print(json.dumps({"columns": ["mean_us", "p95_us", "max_us"], "cases": results}, separators=(",", ":")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    main(json.loads(parser.parse_args().args_file.read_text(encoding="utf-8")))
