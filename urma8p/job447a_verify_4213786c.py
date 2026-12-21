# Copyright (c) 2026 TileXR Project.
# 编译并真机验证已推送到 perf/urma-alltoall-8p-fullmesh 的生产提交 4213786c（隔离目录，不覆盖原构建）。
from job447a_port_measure import call, local, ssh, subprocess, json, revision
import base64, hashlib, re

FIX_REV = '4213786c41a6e6e0eaff5526f91432729d3e03f6'
API_SHA = 'b13d9f3b27f5394ab70d74986d0f79d6477d8449b996128ea06283ede8221f79'
KERN_SHA = '17a3ea8bb479e46c7b903e95483f12ecf5781bde536f08ccf0f49961a93227ff'

repo = local / 'candidate-fix'
subprocess.run(['git', 'init', '-q', str(repo)], check=True)
subprocess.run(['git', '-C', str(repo), 'fetch', '-q', '--depth=1', 'https://github.com/LingquLab/TileXR.git', FIX_REV], check=True, timeout=120, capture_output=True)
api_bytes = subprocess.check_output(['git', '-C', str(repo), 'show', FIX_REV + ':include/tilexr/comm/udma/device/api.h'])
kern_bytes = subprocess.check_output(['git', '-C', str(repo), 'show', FIX_REV + ':src/collectives/kernels/tilexr_alltoall_urma_fullmesh_clos8_kernel.cpp'])
assert hashlib.sha256(api_bytes).hexdigest() == API_SHA
assert hashlib.sha256(kern_bytes).hexdigest() == KERN_SHA

BUILD_CODE = r'''import base64, hashlib, json, shutil, socket, struct, subprocess, tarfile, tempfile
from pathlib import Path

assert socket.gethostname() == 'hyperinstance-q5fbm-00004'
assert Path('/proc/sys/kernel/random/boot_id').read_text().strip() == 'bc07163e-8f78-4e9f-98cc-e064de5c2183'
base = Path('/home/ma-user/modelarts/user-job-dir/clock/urma8p-5f16f81befb3')
archive = base / 'candidate.tar.gz'
assert hashlib.sha256(archive.read_bytes()).hexdigest() == 'a6118117a8802b54feb47d0633b079bd59bafb7300d65835d4191db61a0dc195'
lib = base / 'build/src/collectives/libtilexr-collectives.so'
assert hashlib.sha256(lib.read_bytes()).hexdigest() == '4f158a87dea05969c45d9be8a49d6c6c3b8fc7a530abdea0676696d3f80745a9'

cann = Path('/usr/local/Ascend/ascend-toolkit/latest')
linker = next(p for p in (cann/'bin/ld.lld', cann/'tools/bisheng_compiler/bin/ld.lld', cann/'bin/cce-ld', cann/'tools/bisheng_compiler/bin/cce-ld') if p.is_file())
opts_base = '-xcce -O2 -DCATLASS_ARCH=3510 -mllvm -cce-aicore-stack-size=0x8000 -mllvm -cce-aicore-function-stack-size=0x8000 -mllvm -cce-aicore-record-overflow=true -mllvm -cce-aicore-addr-transform -mllvm -cce-aicore-dcci-insert-for-scalar=false --cce-aicore-arch=dav-c310-vec -DTILEXR_GROUPED_KERNEL_VARIANT_64=1 --cce-aicore-only -std=gnu++17'.split()
opts_base += ['-I' + str(cann / p) for p in ['compiler/tikcpp', 'compiler/tikcpp/tikcfw', 'compiler/tikcpp/tikcfw/impl', 'compiler/tikcpp/tikcfw/interface', 'aarch64-linux/ascendc/include', 'aarch64-linux/include', 'aarch64-linux/pkg_inc', 'aarch64-linux/pkg_inc/runtime']]

with tempfile.TemporaryDirectory() as d:
    src = Path(d)
    with tarfile.open(archive) as tar:
        for m in tar:
            if not m.isfile() or not m.name.startswith(('include/', 'src/collectives/kernels/', '3rdparty/')):
                continue
            assert '..' not in Path(m.name).parts
            tar.extract(m, d)
    k = src / 'src/collectives/kernels'
    kfile = k / 'tilexr_alltoall_urma_fullmesh_clos8_kernel.cpp'
    afile = src / 'include/tilexr/comm/udma/device/api.h'
    kfile.write_bytes(base64.b64decode('KERN_B64'))
    afile.write_bytes(base64.b64decode('API_B64'))
    opts = list(opts_base) + ['-I' + str(p) for p in ['/usr/local/Ascend/driver/kernel/inc', src/'3rdparty', src/'include', k]]
    cmd = ['bash', '-c', 'source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null && exec bisheng "$@"', 'compile'] + opts + ['-c', str(kfile), '-o', 'hy.o']
    r = subprocess.run(cmd, cwd=d, text=True, capture_output=True, timeout=120)
    if r.returncode:
        raise RuntimeError('compile: ' + ' | '.join([x[:200] for x in r.stderr.splitlines() if 'error:' in x][:3] or [r.stderr[-300:]]))
    data = (src / 'hy.o').read_bytes()
    assert data[:6] == bytes([127, 69, 76, 70, 2, 1])
    offset = struct.unpack_from('<Q', data, 40)[0]
    stride, count = struct.unpack_from('<HH', data, 58)
    sections = []
    for i in range(count):
        _, kind, flags, _, pos, size = struct.unpack_from('<IIQQQQ', data, offset + i * stride)
        if kind == 1 and (flags & 4) and size:
            sections.append(data[pos:pos + size])
    assert sections
    digest = hashlib.sha256(b''.join(sections)).hexdigest()
    # 确认 UDMAMemoryBarrier 的 __CCE__/__CCE_IS_AICORE__ 分支已真实生成机器码，与 5f16f81b 基线不同。
    assert digest != 'a9fe3705c978a012645f2eec7d2a338d832d8d76105de7b09d3881396b05e0a2', 'Barrier guard compiled out!'
    vdir = 'cq-exp-fix-4213786c'
    path = base / vdir
    kernels = path / 'tilexr/kernels'
    kernels.mkdir(parents=True, exist_ok=False)
    shutil.copyfile(lib, path / lib.name)
    obj = kernels / 'tilexr_alltoall_urma_fullmesh_clos8_kernel.o'
    subprocess.run([str(linker), '-m', 'aicorelinux', '-Ttext=0', 'hy.o', '--static', '--allow-multiple-definition', '-o', str(obj)], cwd=d, check=True, timeout=30)
    linked = hashlib.sha256(obj.read_bytes()).hexdigest()
    print(json.dumps(dict(stage='fix_build', vdir=vdir, total_bytes=sum(map(len, sections)), digest=digest, linked=linked)))
'''

payload = BUILD_CODE.replace('API_B64', base64.b64encode(api_bytes).decode()).replace('KERN_B64', base64.b64encode(kern_bytes).decode())
r = subprocess.run(ssh + ['python3 -'], input=payload, capture_output=True, text=True, timeout=300)
assert r.returncode == 0, r.stderr[-600:]
info = json.loads(r.stdout.splitlines()[-1])
assert info['stage'] == 'fix_build'
print(json.dumps(dict(stage='fix_build', revision=FIX_REV[:8], vdir=info['vdir'], total_bytes=info['total_bytes'], digest=info['digest'][:16], linked=info['linked'][:16])), flush=True)

from job447a_health import health
before = health()

for tag, iters, run_sec, timeout_sec in [
    ('j447-cqx4-fix-400', 400, 180, 260),
    ('j447-cqx4-fix-4k', 4000, 180, 260),
]:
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
    samples = v.get('occupancy_samples', [])
    rates = [round(y['remote_payload_GBps'], 2) for x in v['ranks'] for y in x['records'] if 'remote_payload_GBps' in y]
    print(json.dumps(dict(
        case=tag,
        fix_revision=FIX_REV[:8],
        iters=iters,
        status=v['status'],
        validated=sum(x['validated'] for x in v['ranks']),
        rate_min=min(rates) if rates else None,
        rate_max=max(rates) if rates else None,
        foreign=sorted({p['device'] for x in samples for p in x.get('processes', []) if not p['owned']}),
        errors=re.findall(r'rank=\d+ FAIL device status [a-z0-9= -]+', json.dumps(v['errors']))[:3],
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
