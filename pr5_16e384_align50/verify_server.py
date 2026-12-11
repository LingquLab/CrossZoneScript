"""CPU-only, strict deployment verification before any resource polling."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

TASK = Path(__file__).parent
sys.path.insert(0, str(TASK))
import cache_tools


def verify(contracts, native_sha, sdk):
    sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
    snapshot = TASK / 'snapshot'
    manifest = json.loads((TASK / 'jit/prepared.json').read_text())
    assert manifest['snapshot'] == str(snapshot)
    assert (manifest['world'], manifest['bs'], manifest['num_experts']) == (16, 256, 384)
    assert manifest['workspace_progress_blocks'] == 217 and manifest['batch_rows'] == 4
    assert manifest['extension_sha256'] == native_sha
    extension = list((snapshot / 'deep_gemm').glob('_C*.so'))
    assert len(extension) == 1 and sha(extension[0]) == native_sha
    for name, digest in contracts.items():
        assert sha(snapshot / name) == digest, name
    assert len(manifest['entries']) == 4
    assert sorted(i['entry'].rsplit('.', 1)[0] for i in manifest['entries']) == ['clock_sleep_until', 'clock_sync', 'mega_moe_dispatch_urma', 'mega_moe_dispatch_urma']
    for item in manifest['entries']:
        folder = TASK / 'jit/cache' / item['entry']
        assert (folder / '.committed').is_file()
        assert sha(folder / 'kernel.o') == item['sha256']
        source = (folder / 'kernel.asc').read_text()
        meta = json.loads((folder / 'meta.json').read_text())
        name = item['entry'].rsplit('.', 1)[0]
        assert name in ('mega_moe_dispatch_urma', 'clock_sync', 'clock_sleep_until')
        assert item['entry'] == name + '.' + cache_tools.cache_key(source, meta)
    runtime = Path(manifest['runtime_cann'])
    real = Path('/usr/local/Ascend/cann-9.3.0')
    info = cache_tools.compiler_info(real)
    assert info == manifest['compiler_info']
    guarded_info = cache_tools.compiler_info(runtime)
    assert guarded_info['version'] == info['version']
    assert guarded_info['linker_version'] == info['linker_version']
    for tool in ('bisheng', 'ld.lld'):
        p = subprocess.run([str(runtime / 'bin' / tool), '--forbidden-compilation-probe'], capture_output=True)
        assert p.returncode == 78
    python = Path('/tmp/codex-pr5-ep32-948612e9/env/bin/python')
    assert python.is_file()
    assert manifest['clock_alignment'] is True and manifest['clock_align_lead_us'] == 200000
    from sdk_check import fingerprint
    assert fingerprint() == sdk, 'TileXR SDK/library differs'
    assert Path('/tmp/codex-pr5-ep32-948612e9/rootinfo-data/hccl_rootinfo.json').is_file()
    assert Path('/tmp/codex-pr5-ep32-948612e9/rootinfo-data/topology.json').is_file()
    p = subprocess.run([str(python), '-c', 'import torch,torch_npu; import deep_gemm; assert hasattr(deep_gemm._C,"_tilexr_clock_mailboxes"); assert all(hasattr(deep_gemm._C,n) for n in ("_clock_align_warmup","_clock_align_sample","_clock_align_sleep_until"))'],
                       cwd=snapshot, capture_output=True, timeout=30)
    assert p.returncode == 0, p.stderr.decode(errors='replace')[-1200:]
    return dict(pass_=True, stock_source_matches=True, native_hash_matches=True,
                cache_entries=4, runtime_compile_guard_verified=True, npu_operator_launched=False)
