"""Measure payload CQ completion latency on the paired EP32 revisions."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shlex

import benchmark
import retest_two_groups


READ = """
import json, struct, sys
from pathlib import Path
path = Path(sys.argv[1])
revision, bs, first, route_hash = sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), sys.argv[5]
receipt = json.loads((path / 'host-result.json').read_text())
assert receipt['revision'] == revision and receipt['passed'] and receipt['clock_aligned']
assert receipt['profile_mode'] == 'full' and receipt['measured'] == 50 and len(receipt['ranks']) == 16
durations = {}
counts = []
for rank in range(first, first + 16):
    folder = path / f'rank{rank}'
    rows = (folder / 'rounds.jsonl').read_text().splitlines()
    assert len(rows) == 60
    queues = json.loads((folder / 'rdma-queues.json').read_text())
    counts.extend(q['payload_wqes'] for q in queues)
    with (folder / 'events.bin').open('rb') as raw:
        for round_id, line in enumerate(rows[10:], 10):
            row = json.loads(line)
            assert (row['revision'], row['bs'], row['rank'], row['round']) == (revision, bs, rank, round_id)
            assert row['verified'] and row['clock_aligned'] and row['tick_hz'] == 1000000000
            assert row['route_sha256'] == route_hash
            assert [c['core'] for c in row['cores'][:16]] == list(range(16))
            for core in row['cores'][:16]:
                profile = core['profile']
                assert not profile['dropped']
                raw.seek(core['event_offset'])
                stamps = {event & 65535: stamp for event, stamp in
                          struct.iter_unpack('<QQ', raw.read(profile['count'] * 16))
                          if event & 65535 in (109, 39)}
                if 109 in stamps:
                    assert stamps[39] > stamps[109]
                    durations[f"{rank}/{round_id}/{core['core']}"] = stamps[39] - stamps[109]
assert sum(counts) % 60 == 0
print(json.dumps([durations, sum(counts) // 60], separators=(',', ':')))
"""


def read_pair(pool, args, bs, revision, tag, route_hash):
    path = (f"/root/ubx-replicate4-rdma-two-groups-bs32-{revision[:7]}"
            f"/full-bs{bs}-f50-{tag}")

    def read(index):
        command = shlex.join(["python3", "-", path, revision, str(bs), str(index * 16), route_hash])
        return json.loads(benchmark.ssh(args["hosts"][index], command, payload=READ.encode(),
                                        timeout=160, stage=f"BS{bs} {revision[:7]} sender events"))

    (left, wqes_left), (right, wqes_right) = pool.map(read, range(2))
    assert left and right and not set(left) & set(right)
    return {**left, **right}, wqes_left + wqes_right


def stats(samples):
    values = benchmark.timings([ticks / 1000 for ticks in samples])
    return [values["samples"], *(round(values[key], 3) for key in ("mean_us", "p95_us", "max_us"))]


def main(args):
    candidate_dir = Path(args["candidate_dir"])
    base_dir = Path(args["destination"])
    assert candidate_dir.is_absolute() and base_dir.is_absolute()
    base_dir.mkdir(parents=True, exist_ok=True)
    base, candidate = args["baseline"], args["candidate"]
    retest_two_groups.TOOLKIT = "/usr/local/Ascend/cann-9.3.0/set_env.sh"
    cases = {}
    with ThreadPoolExecutor(2) as pool:
        for bs in args["batch_sizes"]:
            label = f"replicate4-rdma-two-groups-bs{bs}"
            base_summary = base_dir / f"{label}-{base[:7]}-83-86" / "summary.json"
            candidate_summary = candidate_dir / f"{label}-{candidate[:7]}-83-86" / "summary.json"
            newer = json.loads(candidate_summary.read_text(encoding="utf-8"))
            assert (newer["revision"], newer["bs"], newer["profile_mode"]) == (candidate, bs, "full")
            assert newer["passed"] and newer["clock_aligned"] and newer["verified_ranks"] == 32
            assert newer["hosts"] == args["hosts"] and newer["rdma_gid_indexes"] == args["gid_indexes"]
            route_hash = newer["route_sha256"]
            current, current_wqes = read_pair(pool, args, bs, candidate, args["candidate_tag"], route_hash)
            base_report = retest_two_groups.main(dict(
                args, revision=base, bs=bs, run_name=f"full-bs{bs}-f50-{args['baseline_tag']}",
                profile_mode="full", route_mode="replicate4", route_blocks_per_round=1,
                saved_summary=base_summary if base_summary.is_file() else None,
            ))
            for key in ("bs", "profile_mode", "passed", "clock_aligned", "verified_ranks", "route_sha256",
                        "hosts", "rdma_gid_indexes", "runtime_revision", "warmup", "measured"):
                assert base_report[key] == newer[key], key
            baseline, baseline_wqes = read_pair(pool, args, bs, base, args["baseline_tag"], route_hash)
            matched = baseline.keys() & current.keys()
            cases[bs] = dict(
                baseline=stats(baseline.values()), candidate=stats(current.values()),
                baseline_matched=stats(baseline[key] for key in matched),
                candidate_matched=stats(current[key] for key in matched),
                wqes_per_round=[baseline_wqes, current_wqes],
            )
            (base_dir / f"doorbell-cq-bs{bs}.json").write_text(json.dumps(cases[bs]), encoding="utf-8")
    print(json.dumps(dict(baseline=base, candidate=candidate, measured=50, ranks=32,
                          columns=["n", "mean_us", "p95_us", "max_us"], cases=cases), separators=(",", ":")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    main(json.loads(parser.parse_args().args_file.read_text(encoding="utf-8")))
