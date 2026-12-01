"""Trace the two final-chunk SO writes from rank 10 to rank 59."""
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
