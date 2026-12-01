"""Compare device-observed CQEs and simulator bus events on rank 10."""


def inspect_reclaim(case, revision, digest):
    run = json.loads((case/'unified-result.json').read_text())
    assert (run['revision'], run['kernel_sha256'], run['status'], run['profiling']) == (
        revision, digest, 'sst_and_checker_passed', True)

    rank = 10
    owners = (0, 3, 4, 5)
    peers = [peer for peer in range(64) if peer // 8 != rank // 8]
    coordinates = [(owner, peer, jetty) for owner in owners for peer in peers[owner::16] for jetty in range(2)]
    addresses = {}
    for owner, peer, jetty in coordinates:
        queue = physical_queue_addresses(rank, peer, owner + jetty * 20)
        for key in ('sq_head', 'sq_tail', 'cq_tail', 'cq_db'):
            addresses[queue[key]] = (owner, peer, jetty, key)
        for slot in range(4):
            for offset in (0, 4):
                addresses[queue['cq'] + slot * 64 + offset] = (owner, peer, jetty, f'cqe{slot}')

    _, events = reads(case, rank)
    bus = defaultdict(list)
    for event in events:
        args = event.get('args', {})
        kind = args.get('busPayloadType_')
        if kind not in ('WR_REQ', 'WR_DATA', 'RD_REQ', 'RD_REQ_RESP'):
            continue
        address = args['oriAddr_']
        if isinstance(address, str):
            address = int(address, 0)
        if address in addresses:
            bus[(*addresses[address], kind)].append(round(event['ts'], 3))
    for timestamps in bus.values():
        timestamps.sort()

    trace = json.loads((case/'profile-export/perfetto_trace.with-markers.json').read_text())
    lanes = defaultdict(list)
    for event in trace['traceEvents']:
        if event['pid'] == rank and event['tid'] - 8 in owners:
            lanes[event['tid']].append(event)

    result = {}
    for owner in owners:
        lane = lanes[owner + 8]
        drain = next(event for event in lane if event['name'] == 'InterServerSend CQ drain')
        start, end = drain['ts'], drain['ts'] + drain['dur']
        peer_at = {event['ts']: event['args']['payload'] for event in lane if event['name'] == 'InterCqePeer'}
        consumed = []
        for event in lane:
            if event['name'] != 'InterCqe':
                continue
            qp, tail = divmod(event['args']['payload'], 1 << 14)
            if start <= event['ts'] <= end:
                consumed.append([event['ts'], peer_at[event['ts']], qp, tail])
        consumed.sort()
        gaps = [(round(right - left, 3), left, right)
                for left, right in zip([start] + [row[0] for row in consumed],
                                       [row[0] for row in consumed] + [end])]
        requests = [(time, peer, jetty, key, kind)
                    for (item, peer, jetty, key, kind), times in bus.items()
                    if item == owner and kind in ('RD_REQ', 'WR_REQ')
                    for time in times]
        requests.sort()
        cq_writes = [time for (item, _, _, key, kind), times in bus.items()
                     if item == owner and key.startswith('cqe') and kind == 'WR_DATA'
                     for time in times]
        result[owner + 8] = dict(
            drain_perfetto_us=[start, round(end, 6)], consumed_perfetto=consumed,
            largest_drain_gap_perfetto_us=max(gaps),
            ba_cq_writes=len(cq_writes), last_cq_write_ba_us=max(cq_writes, default=None),
            state_requests_ba=len(requests), latest_state_requests_ba=requests[-6:],
        )

    # The longest SO publication gap lies between two doorbells for peer 59.
    # Look at the affected QP's previous CQ and state without mixing clocks.
    blocked = {}
    for jetty in range(2):
        blocked[jetty] = {
            f'{key}:{kind}': times if len(times) <= 8 else dict(count=len(times), first=times[:3], last=times[-3:])
            for (owner, peer, index, key, kind), times in bus.items()
            if (owner, peer, index) == (3, 59, jetty)
        }
    return dict(rank=rank, aivs=result, rank59_state_ba_us=blocked,
                completion_row=['ts_us', 'peer', 'logical_qp', 'sq_tail'])
