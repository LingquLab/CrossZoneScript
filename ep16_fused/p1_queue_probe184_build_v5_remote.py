"""Build only: preserve production runtime and never initialize an NPU."""
import base64, hashlib, io, json, pathlib, shlex, subprocess, sys, tarfile
root = pathlib.Path('/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1')
work = root / 'p1-queue-probe-v5'
work.mkdir(exist_ok=False)
source = work / 'source'
source.mkdir()
receipt = {'status': 'PREPARING', 'device_launch': False, 'revision': revision,
           'archive_sha256': hashlib.sha256(base64.b64decode(archive)).hexdigest()}
try:
    with tarfile.open(fileobj=io.BytesIO(base64.b64decode(archive))) as bundle:
        for member in bundle.getmembers():
            path = pathlib.PurePosixPath(member.name)
            assert not path.is_absolute() and '..' not in path.parts
            assert member.isfile() or member.isdir()
        bundle.extractall(source)
    header = source / 'deep_ep/include/deep_ep/impls/ep/dispatch_ep16.hpp'
    receipt['header_sha256'] = hashlib.sha256(header.read_bytes()).hexdigest()
    assert receipt['header_sha256'] == 'acd42fce60f1483f01fad30fb42bbdc1770a23358609c9b3bc5695267fe8e3cb'
    cfg = json.loads((root / 'prepare-receipt.json').read_text())
    assert cfg['status'] == 'PREPARED'
    caches = root / 'p0-source-sync512-v1/candidate-jit-cache/cache'
    candidates = sorted(p for p in caches.glob('dispatch.*/meta.json') if (p.parent / '.committed').exists())
    assert candidates, 'No committed P0 dispatch metadata'
    metadata = candidates[0]
    meta = json.loads(metadata.read_text())
    flags = meta['compiler_options']['extra_bisheng_flags']
    assert '-DDEEPEP_LL_RDMA=1' in flags and '-DDEEPEP_EP16_DISPATCH=1' in flags
    argv = ['python3', str(source / 'tests/rdma/ep16_queue_probe.py'), 'build',
            '--workdir', str(work / 'build'), '--source-root', str(source),
            '--metadata', str(metadata), '--cann', cfg['cann'], '--sdk', cfg['sdk']]
    shell = 'set -e\nsource ' + shlex.quote(cfg['cann'] + '/set_env.sh') + '\nexec ' + shlex.join(argv)
    result = subprocess.run(['bash', '-lc', shell], capture_output=True, text=True, timeout=600)
    (work / 'build.stdout.log').write_text(result.stdout)
    (work / 'build.stderr.log').write_text(result.stderr)
    receipt.update(cann=cfg['cann'], sdk=cfg['sdk'], metadata=str(metadata), build_rc=result.returncode)
    if result.returncode:
        raise RuntimeError((result.stdout + result.stderr)[-1800:])
    receipt.update(status='BUILT', workdir=str(work / 'build'),
                   kernel_sha256=hashlib.sha256((work / 'build/kernel.o').read_bytes()).hexdigest())
except Exception as exc:
    receipt.update(status='BUILD_FAILED', error=str(exc)[-1800:])
(work / 'build-receipt.json').write_text(json.dumps(receipt, indent=2))
print(json.dumps(receipt, separators=(',', ':')))
if receipt['status'] != 'BUILT':
    sys.exit(1)
