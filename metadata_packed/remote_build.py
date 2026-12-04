"""Repackage exactly two device headers on the audited historical wheel."""
import base64
import csv
import hashlib
import io
import json
from pathlib import Path
import shlex
import subprocess
import sys
import zipfile

BASE = Path('/mnt/share/ep64-flash-region-x/artifacts-timer/main-timer-fc5a2b9/deep_gemm-0.1.6-cp312-cp312-linux_aarch64.whl')
BASE_SHA = 'da8908d81e30052ac4a12c149729d1c16dedaa534ba8942ab165a41338158b72'
SHARE = Path('/mnt/share/ep64-flash-region-x/artifacts-metadata-packed')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def build(options):
    root = SHARE / options['candidate_commit'] / 'crlf-preserved'
    root.mkdir(parents=True, exist_ok=False)
    (root/'request.json').write_text(json.dumps(options, indent=2))
    assert sha(BASE.read_bytes()) == BASE_SHA
    with zipfile.ZipFile(BASE) as wheel:
        infos = wheel.infolist()
        original = {info.filename: wheel.read(info.filename) for info in infos}
    contents = original.copy()
    assert set(options['headers']) == {
        'deep_gemm/include/deep_gemm/comm/mega_moe.hpp',
        'deep_gemm/include/deep_gemm/mega_moe.hpp'}
    for name, spec in options['headers'].items():
        original_header = contents[name]
        assert sha(original_header.replace(b'\r\n', b'\n')) == spec['base_sha256'], name
        data = base64.b64decode(spec['data'], validate=True)
        assert sha(data) == spec['sha256'], name
        if b'\r\n' in original_header:
            assert original_header.count(b'\r\n') == original_header.count(b'\n'), name
            data = data.replace(b'\n', b'\r\n')
        contents[name] = data
    record = next(name for name in contents if name.endswith('.dist-info/RECORD'))
    rows = io.StringIO(newline='')
    writer = csv.writer(rows, lineterminator='\n')
    for name, data in contents.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b'=').decode()
        writer.writerow((name, '', '') if name == record else (name, 'sha256='+digest, len(data)))
    contents[record] = rows.getvalue().encode()
    target = root / BASE.name
    with zipfile.ZipFile(target, 'w') as wheel:
        for info in infos:
            wheel.writestr(info, contents[info.filename])
    changed = [name for name in original if original[name] != contents[name]]
    assert set(changed) == set(options['headers']) | {record}
    native = {name: sha(data) for name, data in original.items() if name.endswith('.so')}
    assert native == {name: sha(data) for name, data in contents.items() if name.endswith('.so')}
    source = root/'package'
    source.mkdir()
    with zipfile.ZipFile(target) as wheel:
        wheel.extractall(source)
    caches = [Path('/deepep-test/queued-perf-runs/queued-baselines-20261204T144214Z/block_0_historical/node_2/jit'),
              Path('/deepep-test/allgather-runs/route-allgather-20261204T112030Z')]
    meta = None
    for cache in caches:
        for path in sorted(cache.rglob('meta.json')):
            kernel = path.with_name('kernel.asc')
            if kernel.is_file() and 'mega_moe_impl<' in kernel.read_text():
                meta = json.loads(path.read_text())
                break
        if meta:
            break
    assert meta, 'No saved target compiler metadata'
    compiler, linker = Path(meta['compiler_info']['path']), Path(meta['compiler_info']['linker_path'])
    assert compiler.name == 'bisheng' and linker.name == 'ld.lld'
    arch = int(meta['compiler_options']['arch'])
    assert arch == 3510
    includes = [word[2:] for word in shlex.split(meta['command']) if word.startswith('-I')]
    sdk = Path(includes[-1])
    assert sdk.is_dir()
    compiled = []
    for low in (False,):
        for timer in (True,):
            directory = root/f'offline-low{int(low)}-timer{int(timer)}'
            directory.mkdir()
            kernel = directory/'kernel.asc'
            kernel.write_text('#include <deep_gemm/mega_moe.hpp>\nstatic void __instantiate() {\n'
                'auto p = reinterpret_cast<void*>(&deep_gemm::mega_moe::mega_moe_impl<'
                '64,384,1,1024,6,5120,2304,'+str(low).lower()+',0,bfloat16_t,false,'+str(timer).lower()+'>);\n}\n')
            obj, binary = directory/'kernel.rel.o', directory/'kernel.o'
            command = [str(compiler), '-O2', f'--npu-arch=dav-{arch}', '--cce-aicore-only',
                '-mllvm', '-enable-hiipu-vf-loop-unroll', '-mllvm', '-cce-aicore-dcpreload-args=false',
                '--cce-disable-vf-stack-reserved-ubuf', '-std=c++20',
                '-I'+str(source/'deep_gemm/include'), '-I'+str(sdk), str(kernel), '-o', str(obj)]
            link = [str(linker), '-m', 'aicorelinux', '-Ttext', '0', '--no-mmap-output-file', str(obj), '-o', str(binary)]
            shell = 'set -e\nsource /usr/local/Ascend/cann/set_env.sh\n'+shlex.join(command)+'\n'+shlex.join(link)
            with (directory/'compile.log').open('w') as log:
                result = subprocess.run(['bash', '-lc', shell], stdout=log, stderr=subprocess.STDOUT, timeout=300)
            assert result.returncode == 0, str(directory/'compile.log')
            compiled.append(dict(low_latency=low,timer=timer,bytes=binary.stat().st_size,sha256=sha(binary.read_bytes())))
    manifest = dict(candidate_commit=options['candidate_commit'], base_commit=options['base_commit'],
        source_delta_sha256=options['source_delta_sha256'],wheel=str(target),wheel_sha256=sha(target.read_bytes()),
        base_wheel_sha256=BASE_SHA,reused_native_sha256=native,changed_runtime_files=list(options['headers']),
        header_line_endings={name:('CRLF' if b'\r\n' in original[name] else 'LF') for name in options['headers']},
        normalized_candidate_sha256={name:sha(contents[name].replace(b'\r\n',b'\n')) for name in options['headers']},
        runtime_hashes={name.removeprefix('deep_gemm/'):sha(data) for name,data in contents.items()
                        if name.startswith('deep_gemm/') and name.endswith(('.py','.hpp','.so'))})
    (root/'manifest.json').write_text(json.dumps(manifest,indent=2))
    result = dict(ok=True,**{k:v for k,v in manifest.items() if k!='runtime_hashes'},
                  offline_device_compilations=compiled,npu_work_started=False)
    (root/'build-result.json').write_text(json.dumps(result,indent=2))
    return result


if __name__ == '__main__':
    try:
        print(json.dumps(build(json.load(sys.stdin))))
    except Exception as error:
        logs = sorted(SHARE.glob('*/crlf-preserved/offline-low0-timer1/compile.log'), key=lambda p:p.stat().st_mtime)
        errors = []
        if logs:
            errors = [line[:500] for line in logs[-1].read_text(errors='replace').splitlines() if 'error:' in line][:12]
        print(json.dumps(dict(ok=False,reason=type(error).__name__,detail=str(error)[:500],compile_errors=errors)))
        sys.exit(1)
