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

revision, bs, first, route_hash, name = sys.argv[1:]
bs, first = int(bs), int(first)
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

metrics = {key: [[] for _ in range(50)] for key in (
    'planning', 'relay_planning', 'wqe_metadata', 'submit', 'cq_wait', 'doorbell_to_cq', 'rank_span',
    'entry_first_doorbell', 'entry_last_doorbell', 'split_entry_first_doorbell', 'split_doorbell_gap')}
tokens = 0
event_ids = {12, 13, 34, 35, 38, 39, 108, 115, 116}
for rank in range(first, first + 16):
    directory = output / f'rank{rank}'
    queues = json.loads((directory / 'rdma-queues.json').read_text())
    assert len(queues) == 16 and all(q['error'] == 0 and q['producer'] == q['completed'] for q in queues)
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
            metrics['rank_span'][i].append(max(c['profile']['end'] for c in cores) -
                                            min(c['profile']['start'] for c in cores))
            for core in cores[16:40]:
                raw.seek(core['event_offset'])
                count = core['profile']['count']
                data = raw.read(count * 16)
                assert len(data) == count * 16
                plan = [stamp for packed, stamp in struct.iter_unpack('<QQ', data)
                        if packed & 0xffff in (12, 13)]
                assert len(plan) == 2 and plan[0] <= plan[1]
                metrics['relay_planning'][i].append(plan[1] - plan[0])
            for core in cores[:16]:
                raw.seek(core['event_offset'])
                count = core['profile']['count']
                raw_events = raw.read(count * 16)
                assert len(raw_events) == count * 16
                events = {}
                doorbells = []
                for packed, stamp in struct.iter_unpack('<QQ', raw_events):
                    event = packed & 0xffff
                    if event == 108:
                        doorbells.append(stamp)
                    if event in event_ids:
                        # 同核随后接收机内数据，接收规划复用 12/13。取首次发送规划。
                        events.setdefault(event, stamp)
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
assert tokens % 60 == 0
print(json.dumps(dict(run=output.name, tokens=tokens // 60, metrics=metrics), separators=(',', ':')))
"""


def sender_stats(pool, revision, bs, route_hash, run_name):
    def read(index):
        command = shlex.join(["python3", "-", revision, str(bs), str(index * 16), route_hash, run_name])
        return json.loads(benchmark.ssh(HOSTS[index], command, payload=READ_TIMINGS.encode(),
                                        timeout=180, stage=f"BS{bs} send timing"))

    halves = list(pool.map(read, range(2)))
    assert halves[0]["run"] == halves[1]["run"]
    result = {"run": halves[0]["run"], "tokens_per_host": [host["tokens"] for host in halves]}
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
