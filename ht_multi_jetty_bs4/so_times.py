"""Trace cross-server SO writes from rank 10."""
from collections import defaultdict
import json

GM_BYTES = 0x2000000000
SQ_BASE = 0x1900000000
CQ_BASE = 0x1A00000000
DB_BASE = 0x1C00000000
RING_BYTES = 16384 * 64
SENDER, RECEIVER = 10, 59
CHUNK = 3


def reads(case, rank):
    path = case/'OUTPUT/stat_trace'/f'Host{rank}_ba_layer_trace.json'
    raw = json.loads(path.read_text())
    return raw.get('displayTimeUnit'), raw['traceEvents']


def times(events, address, kind, local=False):
    matches = []
    for event in events:
        args = event.get('args', {})
        if args.get('busPayloadType_') != kind:
            continue
        actual = args['oriAddr_']
        if isinstance(actual, str):
            actual = int(actual, 0)
        if local:
            actual %= GM_BYTES
        if actual == address:
            matches.append(event['ts'])
    return sorted(matches)


def inspect_so_times(case, revision, digest):
    run = json.loads((case/'unified-result.json').read_text())
    assert (run['revision'], run['kernel_sha256'], run['status'], run['profiling']) == (
        revision, digest, 'sst_and_checker_passed', True)
    layout = json.loads((case/'fixture-data/trace-offsets.json').read_text())
    dest = layout[RECEIVER]['workspace'] + layout[RECEIVER]['offset_map']['completed']
    sender_unit, source_events = reads(case, SENDER)
    receiver_unit, target_events = reads(case, RECEIVER)
    owner = (RECEIVER - 8) % 16
    channels = []
    for jetty in range(2):
        physical_qp = owner + jetty * 20
        ring = RECEIVER * 40 + physical_qp
        target = dest + ((SENDER * 4 + CHUNK) * 2 + jetty) * 512
        doorbell = DB_BASE + jetty * 0x100000000 + (RECEIVER * 20 + owner) * 64
        # This peer carries only SOs in the fixture, one per chunk on each QP.
        sq_entries = [SENDER * GM_BYTES + SQ_BASE + ring * RING_BYTES + chunk * 64 for chunk in range(4)]
        cq_entry = SENDER * GM_BYTES + CQ_BASE + ring * RING_BYTES + CHUNK * 64
        channels.append(dict(
            jetty=jetty, physical_qp=physical_qp,
            doorbell_wr_req=times(source_events, doorbell, 'WR_REQ', local=True),
            doorbell_wr_data=times(source_events, doorbell, 'WR_DATA', local=True),
            sq_fetch_by_chunk=[times(source_events, addr, 'RD_REQ') for addr in sq_entries],
            last_sq_fetch_resp=times(source_events, sq_entries[-1], 'RD_REQ_RESP'),
            source_wr_req=times(source_events, target, 'WR_REQ'),
            source_wr_data=times(source_events, target, 'WR_DATA'),
            receiver_wr_req=times(target_events, target, 'WR_REQ'),
            receiver_wr_data=times(target_events, target, 'WR_DATA'),
            sender_cqe=times(source_events, cq_entry, 'WR_DATA'),
        ))
    return dict(sender=SENDER, receiver=RECEIVER, aiv=8+owner, chunk=CHUNK,
                display_time_unit=[sender_unit, receiver_unit], channels=channels)


def inspect_sender_aivs(case, revision, digest):
    run = json.loads((case/'unified-result.json').read_text())
    assert (run['revision'], run['kernel_sha256'], run['status'], run['profiling']) == (
        revision, digest, 'sst_and_checker_passed', True)
    _, events = reads(case, SENDER)
    bells, cqes = defaultdict(list), defaultdict(list)
    for event in events:
        args = event.get('args', {})
        kind = args.get('busPayloadType_')
        if kind in ('WR_REQ', 'WR_DATA'):
            address = args['oriAddr_']
            if isinstance(address, str):
                address = int(address, 0)
            local = address % GM_BYTES
            if kind == 'WR_REQ' and DB_BASE <= local < DB_BASE + 0x200000000:
                bells[local].append(round(event['ts'], 3))
            if kind == 'WR_DATA' and address // GM_BYTES == SENDER:
                cqes[local].append(round(event['ts'], 3))

    aivs = (11, 12, 13)
    trace = json.loads((case/'profile-export/perfetto_trace.with-markers.json').read_text())
    lanes = {aiv: [] for aiv in aivs}
    for event in trace['traceEvents']:
        if event['pid'] == SENDER and event['tid'] in lanes:
            lanes[event['tid']].append(event)
    report = {}
    for aiv, lane in lanes.items():
        stages = {event['name']: [event['ts'], event['dur']] for event in lane if event['ph'] == 'X'}
        ready = defaultdict(list)
        pending = defaultdict(list)
        waits = []
        for event in lane:
            name = event['name']
            if name == 'SendChunkReady':
                ready[event['args']['chunk']].append(event['ts'])
            if name in ('InterReadyWaitBegin', 'InterReadyWaitEnd'):
                payload = event['args']['payload']
                if name == 'InterReadyWaitBegin':
                    pending[payload].append(event['ts'])
                elif pending[payload]:
                    start = pending[payload].pop(0)
                    waits.append([round(event['ts'] - start, 3), payload & 0x7fff, start, event['ts']])

        owner = aiv - 8
        peers = [p for p in range(64) if p // 8 != SENDER // 8][owner::16]
        submissions = []
        unexpected_counts = []
        for peer in peers:
            for jetty in range(2):
                doorbell = DB_BASE + jetty * 0x100000000 + (peer * 20 + owner) * 64
                ring = peer * 40 + owner + jetty * 20
                cqe = [cqes[CQ_BASE + ring * RING_BYTES + chunk * 64] for chunk in range(4)]
                if len(bells[doorbell]) != 4 or any(len(entry) != 1 for entry in cqe):
                    unexpected_counts.append([peer, jetty, len(bells[doorbell]), list(map(len, cqe))])
                    continue
                for chunk, bell in enumerate(sorted(bells[doorbell])):
                    previous_cqe = cqe[chunk - 1][0] if chunk else None
                    submissions.append([bell, chunk, peer, jetty, cqe[chunk][0], previous_cqe])
        submissions.sort()
        gaps = sorted((round(right[0] - left[0], 3), left, right)
                      for left, right in zip(submissions, submissions[1:]))
        report[aiv] = dict(peers=peers, stages_perfetto_us=stages,
                           latest_ready_perfetto_us={k: max(v) for k, v in ready.items()},
                           longest_ready_wait_perfetto_us=max(waits, default=None),
                           submissions=len(submissions), unexpected_counts=unexpected_counts,
                           longest_bell_gaps_ba_us=gaps[-3:][::-1],
                           last_cqe_ba_us=max((row[4] for row in submissions), default=None))
    return dict(rank=SENDER, bell_row=['bell_us', 'chunk', 'peer', 'jetty', 'cqe_us', 'prev_cqe_same_qp_us'],
                wait_row=['duration_us', 'chunk', 'start_us', 'end_us'], aivs=report)
