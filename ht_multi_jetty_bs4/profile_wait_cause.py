"""Compare the recorded final-ready and inter-server CQ tails on green."""
import json
from pathlib import Path

TARGET_RANK = 59
SLOW_SEND_RANK = 10
CHUNKS = 4
RANKS = 64
RANKS_PER_SERVER = 8
ROW_BYTES = 512


def slow_wait(trace):
    events = json.loads(trace.read_text())['traceEvents']
    waits = [event for event in events if event['name'] == 'FinalReduce wait' and event['ph'] == 'X']
    wait = max(waits, key=lambda event: event['dur'])
    assert wait['pid'] == TARGET_RANK
    args = wait['args']
    chunk = args['chunk']
    track = [event for event in events if event['pid'] == wait['pid'] and event['tid'] == wait['tid']]
    local = next(event for event in track if event['name'] == 'FinalLocalReady'
                 and event['args']['chunk'] == chunk)
    cross_name = 'InterServerSend CQ drain'
    sender = {str(aiv): {event['name']: [event['ts'], event['dur']] for event in events
                        if event['pid'] == SLOW_SEND_RANK and event['tid'] == aiv and event['ph'] == 'X'
                        and event['name'] in ('InterServerSend', cross_name)}
              for aiv in (8, 11)}
    return dict(rank=wait['pid'], aiv=wait['tid'], chunk=chunk,
                wait_start_us=wait['ts'], local_ready_us=local['ts'],
                all_ready_us=round(wait['ts'] + wait['dur'], 6), wait_us=wait['dur'],
                sender_rank=SLOW_SEND_RANK, sender_aiv_stage_start_and_duration_us=sender)


def completions(case, chunk):
    layout = json.loads((case/'fixture-data/trace-offsets.json').read_text())[TARGET_RANK]
    base, offsets = layout['workspace'], layout['offset_map']
    server = TARGET_RANK // RANKS_PER_SERVER
    expected = {}
    for rank in range(RANKS):
        if rank // RANKS_PER_SERVER == server:
            continue
        for jetty in range(2):
            index = (rank * CHUNKS + chunk) * 2 + jetty
            expected[base + offsets['completed'] + index * ROW_BYTES] = (rank, jetty)
    trace = case/'OUTPUT/stat_trace'/f'Host{TARGET_RANK}_ba_layer_trace.json'
    data = json.loads(trace.read_text())
    events = data['traceEvents'] if isinstance(data, dict) else data
    matched = {}
    for event in events:
        args = event.get('args', {})
        if args.get('busPayloadType_') != 'WR_DATA':
            continue
        address = args.get('oriAddr_')
        if isinstance(address, str):
            address = int(address, 0)
        if address in expected:
            entry = expected[address]
            matched[entry] = min(event['ts'], matched.get(entry, event['ts']))
    arrivals = sorted((stamp, rank, jetty) for (rank, jetty), stamp in matched.items())
    return dict(expected=len(expected), seen=len(matched), earliest=arrivals[0] if arrivals else None,
                latest=arrivals[-6:], display_time_unit=data.get('displayTimeUnit') if isinstance(data, dict) else None)


def analyze(profile, baseline):
    records = [json.loads((case/'unified-result.json').read_text()) for case in (profile, baseline)]
    assert all(run['status'] == 'sst_and_checker_passed' for run in records)
    for field in ('kernel_sha256', 'plans_sha256', 'exports_sha256'):
        assert records[0][field] == records[1][field], field
    wait = slow_wait(profile/'profile-export'/'perfetto_trace.with-markers.json')
    result = dict(wait=wait, sim_us=[run['sim_us'] for run in records])
    for label, case in (('profiled', profile), ('unprofiled', baseline)):
        try:
            result[label] = completions(case, wait['chunk'])
        except (OSError, ValueError, KeyError) as error:
            result[label] = {'trace_read_error': type(error).__name__}
    return result
