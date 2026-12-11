"""Reuse the verified unchanged Host extension, prepare EP16/E384 device variants without NPU use."""
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tarfile
import time

CFG = {}
task = Path(CFG['task'])
result = dict(stage='reuse_verified_host', pass_=False, commit=CFG['commit'],
              pr_source_modified=False, npu_initialized=False, npu_operator_launched=False)
began = time.monotonic()
try:
    source = Path(CFG['prior_snapshot'])
    for name, digest in CFG['contracts'].items():
        assert hashlib.sha256((source / name).read_bytes()).hexdigest() == digest, name
    extension = next((source / 'deep_gemm').glob('_C*.so'))
    assert hashlib.sha256(extension.read_bytes()).hexdigest() == CFG['native_sha256']
    target = task / 'snapshot'
    shutil.copytree(source, target, dirs_exist_ok=True)
    for name, digest in CFG['contracts'].items():
        assert hashlib.sha256((target / name).read_bytes()).hexdigest() == digest, name
    result.update(snapshot=str(target), native_sha256=CFG['native_sha256'], host_extension_reused=True)
    result['stage'] = 'offline_device_build'
    sys.path.insert(0, str(task))
    from offline_cache import prepare
    from sdk_check import fingerprint
    result['sdk_fingerprint'] = fingerprint()
    ready = prepare(task, '/usr/local/Ascend/cann-9.3.0')
    result['prepared_cache'] = ready
    archive = task.parent / 'pr5-70e9921-16p-e384-align50-bs256-prepared.tar.gz'
    with tarfile.open(archive, 'w:gz') as out:
        for name in ('snapshot', 'jit', 'offline_cache.py', 'cache_tools.py', 'sdk_check.py'):
            out.add(task / name, arcname=name, recursive=True)
    result.update(stage='host_and_offline_device_ready', pass_=True, archive=str(archive),
                  archive_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(), archive_bytes=archive.stat().st_size)
except Exception as exc:
    result.update(error_type=type(exc).__name__, error=str(exc)[-1000:])
    result['first_errors'] = [line[:900] for log in sorted((task / 'jit').glob('offline-*/build.log'))
                             for line in log.read_text(errors='replace').splitlines()
                             if any(word in line for word in ('fatal error:', 'error:', 'RuntimeError:'))][:8]
result['seconds'] = round(time.monotonic() - began, 3)
(task / 'build-result.json').write_text(json.dumps(result, indent=2))
print(json.dumps(result))
