# Copyright (c) 2026 TileXR Project.
# 使用已验证的 v3_stdsb 隔离构建（cq-exp-v2-stdsb，含完整 HEAD_MISMATCH 与 CQE_NONSEQ 实时审计）
# 进行跨越多次 16384 队列回绕的长测验证（4000 轮 × 2 + 10000 轮 × 1）。
from job447a_port_measure import call, local, ssh, subprocess, json, revision
import re

VERIFY_CODE = r'''import hashlib, json, socket
from pathlib import Path

assert socket.gethostname() == 'hyperinstance-q5fbm-00004'
assert Path('/proc/sys/kernel/random/boot_id').read_text().strip() == 'bc07163e-8f78-4e9f-98cc-e064de5c2183'
base = Path('/home/ma-user/modelarts/user-job-dir/clock/urma8p-5f16f81befb3')
vdir = base / 'cq-exp-v2-stdsb'
obj = vdir / 'tilexr/kernels/tilexr_alltoall_urma_fullmesh_clos8_kernel.o'
lib = vdir / 'libtilexr-collectives.so'
assert obj.is_file() and lib.is_file()
linked = hashlib.sha256(obj.read_bytes()).hexdigest()
assert linked.startswith('1244bdb490a19c26'), linked
assert hashlib.sha256(lib.read_bytes()).hexdigest() == '4f158a87dea05969c45d9be8a49d6c6c3b8fc7a530abdea0676696d3f80745a9'
print(json.dumps(dict(stage='reuse_stdsb', vdir='cq-exp-v2-stdsb', linked=linked)))
'''

r = subprocess.run(ssh + ['python3 -'], input=VERIFY_CODE, capture_output=True, text=True, timeout=60)
assert r.returncode == 0, r.stderr[-500:]
info = json.loads(r.stdout.splitlines()[-1])
assert info['stage'] == 'reuse_stdsb'
print(json.dumps(dict(stage='reuse_stdsb', vdir=info['vdir'], linked=info['linked'][:16])), flush=True)

def decode_detail(x):
    if not (x >> 63):
        return dict(raw=x)
    code = x & 0xff
    if code == 0xff:
        return dict(kind='CQ_TIMEOUT', r0=(x>>62)&1, r1=(x>>61)&1, r2=(x>>60)&1, sq_ok=(x>>59)&1,
                    pending=(x>>55)&0xf, rang_diff=(x>>51)&0xf, front_diff=(x>>47)&0xf,
                    had_nonseq=(x>>46)&1, sq_tail=(x>>32)&0x3fff, cq_slot=(x>>18)&0x3fff, prev_entry_lo10=(x>>8)&0x3ff)
    if code == 0xfe:
        return dict(kind='CQ_INVALID', r0=(x>>62)&1, tail_idx=(x>>48)&0x3fff, curr_entry=(x>>34)&0x3fff,
                    prev_entry=(x>>20)&0x3fff, rang_diff=(x>>16)&0xf, front_diff=(x>>12)&0xf, rem=(x>>8)&0xf)
    if code == 0xfd:
        return dict(kind='HEAD_MISMATCH', exp_head=(x>>48)&0x3fff, rang_head=(x>>34)&0x3fff,
                    frontier=(x>>20)&0x3fff, tail_lo12=(x>>8)&0xfff)
    if code == 0xfc:
        return dict(kind='CQE_NONSEQ', tail_idx=(x>>48)&0x3fff, curr_entry=(x>>34)&0x3fff,
                    prev_entry=(x>>20)&0x3fff, completed_bb=(x>>12)&0xff, rem=(x>>8)&0xf)
    return dict(kind='OTHER', code=code, raw=hex(x))

from job447a_health import health
before = health()

schedule = [
    ('j447-cqx3-stdsb-4k-0', 4000, 180, 260),
    ('j447-cqx3-stdsb-4k-1', 4000, 180, 260),
    ('j447-cqx3-stdsb-10k-0', 10000, 240, 320),
]

for tag, iters, run_sec, timeout_sec in schedule:
    v, rc = call(tag, dict(
        action='run_smoke',
        operator_mode='hybrid',
        weights=[7, 6, 2],
        variant_dir=info['vdir'],
        linked=info['linked'],
        watch_occupancy=True,
        peer_bytes=134217728,
        checks=8,
        warmup=10,
        iterations=iters,
        batches=1,
        run_seconds=run_sec,
        chunk_kib=2048,
        payload_batch=4,
        require_device_status=True,
        timeout=timeout_sec,
    ))
    if not v or 'ranks' not in v:
        raise RuntimeError(tag + ': ' + (str(v)[:600] if v else 'No structured result'))
    assert v['revision'] == revision and len(v['ranks']) == 8
    decoded = [decode_detail(int(raw)) for raw in re.findall(r'detail=(\d+)', json.dumps(v['errors']))[:4]]
    samples = v.get('occupancy_samples', [])
    rates = [round(y['remote_payload_GBps'], 2) for x in v['ranks'] for y in x['records'] if 'remote_payload_GBps' in y]
    print(json.dumps(dict(
        case=tag,
        variant='v3_stdsb',
        iters=iters,
        status=v['status'],
        validated=sum(x['validated'] for x in v['ranks']),
        rate_min=min(rates) if rates else None,
        rate_max=max(rates) if rates else None,
        foreign=sorted({p['device'] for x in samples for p in x.get('processes', []) if not p['owned']}),
        errors=re.findall(r'rank=\d+ FAIL device status [a-z0-9= -]+', json.dumps(v['errors']))[:3],
        decoded=decoded,
    )), flush=True)
    state, rc2 = call(tag + '-after', dict(action='inspect_device_availability', timeout=45))
    assert not rc2 and state['idle_device_count'] == 8 and not state['processes']

after = health()
both = before.keys() & after.keys()
print(json.dumps(dict(
    stage='link_counters',
    matched=len(both),
    missing=120 - len(both),
    changed={k: [before[k], after[k]] for k in sorted(both) if before[k] != after[k]},
)), flush=True)
