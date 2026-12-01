"""Inspect the final same-server payload and SO on matching SST queues."""
from collections import Counter, defaultdict
import json
import re

GM, RING, ROW = 0x2000000000, 16384 * 64, 512
SQ, CQ, STATE = 0x1900000000, 0x1A00000000, 0x1B00000000
DB, CDB = 0x1C00000000, 0x1B01000000
PLANE = 64 * 40 * 64
FULLMESH = (16, 36, 17, 37, 18, 38, 19, 39)
ARGS = re.compile(rb'\{[^{}]*"oriAddr_"[^{}]*\}')
ACTIONS = {kind: ('"' + kind + '"').encode() for kind in ('RD_REQ', 'RD_REQ_RESP', 'WR_REQ', 'WR_DATA')}


def integer(value):
    if isinstance(value, str):
        return int(value, 0)
    return int(value)


def sample(case, rank, peer):
    local = peer % 8
    slot = FULLMESH[local]
    ring = peer * 40 + slot
    base = rank * GM
    die, physical = divmod(slot, 20)
    states = {base + STATE + ring * 64 + n*PLANE: name for n, name in enumerate(
        ('wqe_count', 'sq_head', 'sq_tail', 'cq_head', 'cq_tail'))}
    states[base + CDB + ring*64] = 'cq_db'
    db = DB + die*0x100000000 + (peer*20 + physical)*64
    sq = base + SQ + ring*RING
    cq = base + CQ + ring*RING
    trace = case / 'OUTPUT/stat_trace'
    raw = (trace / f'Host{rank}_ba_layer_trace.json').read_bytes()
    events = defaultdict(Counter)
    trace_schema = set()
    for match in ARGS.finditer(raw):
        record = match[0]
        if not any(marker in record for marker in ACTIONS.values()):
            continue
        event = json.loads(record)
        kind = event.get('busPayloadType_')
        address = integer(event['oriAddr_'])
        if kind not in ACTIONS:
            continue
        trace_schema.update(event)
        if address % GM == db:
            events['sq_db'][kind] += 1
        if address in states:
            events[states[address]][kind] += 1
        for label, origin in (('sq',sq), ('cq',cq)):
            if 0 <= address-origin < 16*64:
                lane, offset = divmod(address-origin, 64)
                events[f'{label}_{lane}'][f'{kind}+{offset}'] += 1
    dl = (trace / f'Host{rank}_dl_layer_trace.json').read_bytes()
    # Retain only structural keys and fixed marker counts from the device trace.
    dl_keys = {key.decode() for key in re.findall(rb'"([A-Za-z_][A-Za-z0-9_]{0,47})"\s*:', dl[:65536])}
    return dict(rank=rank, peer=peer, qp=slot, events=events,
                ba_fields=sorted(trace_schema), dl_fields=sorted(dl_keys),
                dl_address_mentions={label: sum(dl.count(rep) for rep in {str(addr).encode(), hex(addr).encode()})
                                     for label,addr in (*((name,addr) for addr,name in states.items()),
                                                        ('sq_tail_bb',sq+13*64),('cq_payload_bb',cq+12*64))})


def inspect_return_tail(case):
    record = json.loads((case/'unified-result.json').read_text())
    assert record['kernel_sha256'] == '0556fba34ee09e3dcbc99be267f718d0bd895f75821539c0763949b675591c20'
    samples = [sample(case,rank,peer) for rank,peer in ((0,1),(0,2),(1,2),(7,0),(63,56))]
    print(json.dumps(dict(kernel=record['kernel_sha256'], samples=samples), separators=(',',':')))
