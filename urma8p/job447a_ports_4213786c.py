# Copyright (c) 2026 TileXR Project.
# 使用已验证的正式提交 4213786c 隔离构建（cq-exp-fix-4213786c），先测纯 Clos6+Clos2（0:6:2，64 端点），
# 再测混合 Fullmesh+Clos6+Clos2（7:6:2，120 端点），核对每口 TX/RX、共同窗口与 8 rank 校验。
from job447a_port_measure import call, local, ssh, subprocess, json, revision
import re

VERIFY_CODE = r'''import hashlib, json, socket
from pathlib import Path

assert socket.gethostname() == 'hyperinstance-q5fbm-00004'
assert Path('/proc/sys/kernel/random/boot_id').read_text().strip() == 'bc07163e-8f78-4e9f-98cc-e064de5c2183'
base = Path('/home/ma-user/modelarts/user-job-dir/clock/urma8p-5f16f81befb3')
vdir = base / 'cq-exp-fix-4213786c'
obj = vdir / 'tilexr/kernels/tilexr_alltoall_urma_fullmesh_clos8_kernel.o'
lib = vdir / 'libtilexr-collectives.so'
assert obj.is_file() and lib.is_file()
linked = hashlib.sha256(obj.read_bytes()).hexdigest()
assert linked.startswith('70c60b31bdbe4685'), linked
assert hashlib.sha256(lib.read_bytes()).hexdigest() == '4f158a87dea05969c45d9be8a49d6c6c3b8fc7a530abdea0676696d3f80745a9'
print(json.dumps(dict(stage='reuse_fix_4213786c', vdir='cq-exp-fix-4213786c', linked=linked)))
'''

r = subprocess.run(ssh + ['python3 -'], input=VERIFY_CODE, capture_output=True, text=True, timeout=60)
assert r.returncode == 0, r.stderr[-500:]
info = json.loads(r.stdout.splitlines()[-1])
assert info['stage'] == 'reuse_fix_4213786c'
print(json.dumps(dict(stage='reuse_fix_4213786c', vdir=info['vdir'], linked=info['linked'][:16])), flush=True)

def read_rank_rates(mode, tag):
    code = f"""import json
from pathlib import Path
d = Path('/home/ma-user/modelarts/user-job-dir/clock/urma8p-5f16f81befb3/ports-{mode}-{tag}')
rates = []
for r in range(8):
    p = d / f'rank{{r}}.log'
    if not p.is_file(): continue
    for line in p.read_text(errors='replace').splitlines():
        try: v = json.loads(line)
        except Exception: continue
        if isinstance(v, dict) and 'remote_payload_GBps' in v:
            rates.append(round(v['remote_payload_GBps'], 2))
print(json.dumps(dict(rates=rates)))
"""
    res = subprocess.run(ssh + ['python3 -'], input=code, capture_output=True, text=True, timeout=30)
    if res.returncode == 0 and res.stdout.strip():
        return json.loads(res.stdout.splitlines()[-1]).get('rates', [])
    return []

def summarize_per_device(per_port):
    by_dev_role = {}
    for row in per_port:
        k = (row['device'], row['role'])
        by_dev_role.setdefault(k, []).append(row)
    out = {}
    for (dev, role), rows in sorted(by_dev_role.items()):
        out.setdefault(role, []).append(dict(
            dev=dev,
            n=len(rows),
            tx_sum=round(sum(x['TX']['mean'] for x in rows), 1),
            rx_sum=round(sum(x['RX']['mean'] for x in rows), 1),
            tx_min=round(min(x['TX']['min'] for x in rows), 1),
            rx_min=round(min(x['RX']['min'] for x in rows), 1),
        ))
    return out

from job447a_health import health
before = health()

# Step 0: Quick unsampled 400-iter pure Clos6+Clos2 (0:6:2) baseline check
v0, rc0 = call('j447-cqx5-clos062-400', dict(
    action='run_smoke',
    operator_mode='hybrid',
    weights=[0, 6, 2],
    variant_dir=info['vdir'],
    linked=info['linked'],
    watch_occupancy=True,
    peer_bytes=134217728,
    checks=8,
    warmup=10,
    iterations=400,
    batches=1,
    run_seconds=180,
    chunk_kib=2048,
    payload_batch=4,
    require_device_status=True,
    timeout=260,
))
assert v0 and 'ranks' in v0, str(v0)[:500]
rates0 = [round(y['remote_payload_GBps'], 2) for x in v0['ranks'] for y in x['records'] if 'remote_payload_GBps' in y]
print(json.dumps(dict(
    case='j447-cqx5-clos062-400',
    weights=[0, 6, 2],
    iters=400,
    status=v0['status'],
    validated=sum(x['validated'] for x in v0['ranks']),
    rate_min=min(rates0) if rates0 else None,
    rate_max=max(rates0) if rates0 else None,
    errors=re.findall(r'rank=\d+ FAIL device status [a-z0-9= -]+', json.dumps(v0['errors']))[:2],
)), flush=True)
st0, rc_st0 = call('j447-cqx5-clos062-400-after', dict(action='inspect_device_availability', timeout=45))
assert not rc_st0 and st0['idle_device_count'] == 8 and not st0['processes']
assert v0['status'] == 'PASS' and sum(x['validated'] for x in v0['ranks']) == 8

# Step 1 & Step 2: 64-endpoint Clos6+Clos2 (0:6:2) then 120-endpoint Hybrid (7:6:2)
for tag, mode, weights, iters in [
    ('j447-cqx5-clos062-ports', 'clos', [0, 6, 2], 12000),
    ('j447-cqx5-hy762-ports', 'hybrid', [7, 6, 2], 20000),
]:
    v, rc = call(tag, dict(
        action='run_port_screen',
        operator_mode=mode,
        weights=weights,
        variant_dir=info['vdir'],
        linked=info['linked'],
        screen_iterations=iters,
        screen_samples=1,
        screen_workers=16,
        screen_timeout=260,
        timeout=380,
    ))
    assert v and v.get('stage') == 'port_screen', str(v)[:500]
    (local / (tag + '-port-screen.json')).write_text(json.dumps(v, ensure_ascii=False, indent=2), encoding='utf-8')
    rank_rates = read_rank_rates(mode, tag)
    compact_groups = [
        dict(
            role=g['role'],
            n=g['endpoints'],
            tx_min=round(g['TX_min'], 1),
            tx_mean=round(g['TX_mean'], 1),
            tx_max=round(g['TX_max'], 1),
            rx_min=round(g['RX_min'], 1),
            rx_mean=round(g['RX_mean'], 1),
            rx_max=round(g['RX_max'], 1),
        )
        for g in v.get('groups', [])
    ]
    dev_summary = summarize_per_device(v.get('per_port', []))
    print(json.dumps(dict(
        case=tag,
        mode=mode,
        weights=weights,
        iters=iters,
        status=v.get('status'),
        functional_check=v.get('functional_check'),
        endpoints=v.get('physical_endpoints'),
        active_samples=v.get('active_window_samples'),
        rate_min=min(rank_rates) if rank_rates else None,
        rate_max=max(rank_rates) if rank_rates else None,
        groups=compact_groups,
        error=v.get('error') or v.get('execution_error'),
    )), flush=True)
    # Also print worst 3 endpoints by min(TX, RX) for quick anomaly screening
    per_port = v.get('per_port', [])
    if per_port:
        worst = sorted(per_port, key=lambda x: min(x['TX']['min'], x['RX']['min']))[:3]
        print(json.dumps(dict(
            case=tag,
            worst3=[dict(d=x['device'], u=x['udie'], p=x['port'], role=x['role'],
                         tx=round(x['TX']['min'], 1), rx=round(x['RX']['min'], 1)) for x in worst],
        )), flush=True)
    st, rc_st = call(tag + '-after', dict(action='inspect_device_availability', timeout=45))
    assert not rc_st and st['idle_device_count'] == 8 and not st['processes']

after = health()
both = before.keys() & after.keys()
print(json.dumps(dict(
    stage='link_counters',
    matched=len(both),
    missing=120 - len(both),
    changed={k: [before[k], after[k]] for k in sorted(both) if before[k] != after[k]},
)), flush=True)
