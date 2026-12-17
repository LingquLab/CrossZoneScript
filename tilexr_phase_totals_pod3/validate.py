"""按真实周期频率复算预热 20 次与正式 80 次的分段总时长，并检查所有 rank、目标地址和保护区记录。"""
from statistics import mean, median
import math


def validate(config, result):
    world = config['world']
    single = world == 8
    peers = set(range(8)) if single else {8, 12}
    launches, copies = 1, 80
    marker_count, end_marker = 4, 3
    rounds = len(peers)
    scope = config['expected_timing_scope']
    assert world == 16 and config['copies_per_kernel'] == 80 and config['samples_per_target'] == 1
    assert scope == 'ub_to_remote_pipe_mte3_warmup20_measure80_phase_totals'
    states = result.get('states', [])
    closed = [row for state in states for row in state.get('closed', [])]
    ready = [row for state in states for row in state.get('ready', [])]
    samples = [row for state in states for row in state.get('samples', [])]
    cases = [row for state in states for row in state.get('cases', [])]
    addresses = [row for state in states for row in state.get('addresses', [])]
    sent = [row for row in addresses if row.get('stage') == 'address_row']
    received = [row for row in addresses if row.get('stage') == 'receiver_address_row']
    errors = []

    def check(ok, label):
        if not ok:
            errors.append(label)

    def counters(row):
        return all(row.get(key) == value for key, value in
                   [('iterations', 80), ('total_iterations', 100),
                    ('warmup_iterations', 20), ('measured_iterations', 80)])

    check(result.get('phase') == 'FINISHED', 'batch_not_finished')
    check(len(states) == world // 8 and all(s.get('exit') == 0 and not s.get('errors') for s in states), 'rank_exit_or_error')
    check(len(ready) == world and {r['rank'] for r in ready} == set(range(world)), 'missing_ready_ranks')
    check(len(closed) == world and {r['rank'] for r in closed} == set(range(world))
          and all(r.get('status') == 'PASS' and r.get('rounds') == rounds for r in closed), 'missing_closed_ranks')
    frequencies = {r['rank']: r.get('cycles_per_second', 0) for r in ready}
    check(all(f > 0 for f in frequencies.values()), 'invalid_cycle_frequency')
    check(len(cases) == len(peers) and {r.get('peer') for r in cases} == peers, 'missing_or_duplicate_cases')
    check(len(samples) == len(peers) * launches, 'unexpected_sample_count')
    verified_cases = []
    for peer in sorted(peers):
        rows = [r for r in samples if r.get('peer') == peer]
        check(len(rows) == launches and {r.get('sample') for r in rows} == set(range(launches)), 'samples_peer_' + str(peer))
        for row in rows:
            freq = frequencies.get(row.get('rank'), 0)
            ticks = row.get('ticks', [])
            ok = (freq > 0 and len(ticks) == marker_count and ticks[end_marker] > ticks[0] and all(a <= b for a,b in zip(ticks,ticks[1:])) and counters(row)
                  and row.get('payload_and_guards') is True and row.get('bytes') == 512
                  and row.get('buffers') == 1 and row.get('rank') == 0)
            if ok:
                duration = (ticks[3] - ticks[2]) * 1e6 / freq
                ok = (math.isfinite(row['total_us']) and row['total_us'] > 0
                      and abs(row['batch_total_us'] - duration) < 0.005
                      and abs(row['total_us'] - duration / copies) < 0.0001)
                ok = (ok and ticks[1] > ticks[0]
                      and abs(row['warmup_total_us'] - (ticks[1]-ticks[0])*1e6/freq) < 0.005
                      and abs(row['measured_total_us'] - duration) < 0.005
                      and abs(row['whole100_total_us'] - (ticks[3]-ticks[0])*1e6/freq) < 0.005)
            check(ok, 'invalid_timing_peer_' + str(peer))
        summaries = [r for r in cases if r.get('peer') == peer]
        if rows and len(summaries) == 1:
            case = summaries[0]
            values = sorted(r['total_us'] for r in rows)
            check(counters(case) and case.get('timing_scope') == scope
                  and case.get('sender') == 0 and case.get('samples') == launches
                  and case.get('bytes') == 512 and case.get('reply_bytes') == 0
                  and abs(case['mean_us'] - mean(values)) < 0.001
                  and abs(case['p50_us'] - median(values)) < 0.001
                  and abs(case['p95_us'] - values[(len(values) * 95 + 99) // 100 - 1]) < 0.001
                  and abs(case['mean_batch_us'] - mean(r['batch_total_us'] for r in rows)) < 0.01,
                  'invalid_summary_peer_' + str(peer))
            verified_cases.append(dict(case, verified_mean_batch_us=mean(r['batch_total_us'] for r in rows),
                                       verified_mean_per_copy_us=mean(r['batch_total_us']/copies for r in rows),
                                       warmup_total_us=rows[0]['warmup_total_us'],
                                       measured_total_us=rows[0]['measured_total_us'],
                                       whole100_total_us=rows[0]['whole100_total_us'],
                                       warmup_mean_us=rows[0]['warmup_total_us']/20,
                                       measured_mean_us=rows[0]['measured_total_us']/80,
                                       marker_ticks=rows[0]['ticks'],cycles_per_second=frequencies[0]))
    try:
        address_valid = (len(sent) == len(received) == len(peers)
                         and {r['peer'] for r in sent} == peers
                         and {r['rank'] for r in received} == peers
                         and len({r['source_begin'] for r in sent}) == 1
                         and all(r['bytes'] == 512 and r['row'] == 0 and r['token'] == 0
                                 and int(r['source_begin'], 16) % 512 == 0
                                 and int(r['mapped_destination_begin'], 16) % 512 == 0
                                 and int(r['source_end_exclusive'], 16) - int(r['source_begin'], 16) == 512
                                 and int(r['mapped_destination_end_exclusive'], 16) - int(r['mapped_destination_begin'], 16) == 512 for r in sent)
                         and all(r['bytes'] == 512 and r['row'] == 0
                                 and int(r['local_destination_begin'], 16) % 512 == 0
                                 and int(r['local_destination_end_exclusive'], 16) - int(r['local_destination_begin'], 16) == 512 for r in received))
    except (KeyError, TypeError, ValueError):
        address_valid = False
    check(address_valid, 'address_alignment_or_coverage')
    cleanup = result.get('cleanup', [])
    check(len(cleanup) == world // 8 and all(r.get('owned_remaining') == 0 for r in cleanup), 'cleanup_unconfirmed')
    check(not result.get('performance_contended', False), 'external_occupancy_observed')
    return dict(status='PASS' if not errors else 'NOT_PASS', validation_errors=errors,
                ranks_verified=len(closed), address_alignment_verified=address_valid,
                packet_bytes=512, source_local_device=0, iterations_per_kernel=100,
                warmup_iterations_per_kernel=20, measured_iterations_per_kernel=100,
                warmups_per_target=0, samples_per_target=launches,
                cases=verified_cases, addresses=addresses)
