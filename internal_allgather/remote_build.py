"""Build the exact kernel-internal route candidate, including offline device compilation."""
import hashlib
import base64
import csv
import io
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tarfile
import zipfile

SHARE = Path('/mnt/share/ep64-flash-region-x/artifacts-internal-allgather')
PYTHON = '/usr/local/python3.12.13/bin/python'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def setup():
    return '\n'.join(['set -e', 'source /usr/local/Ascend/cann/set_env.sh',
        'unset PYTHONHOME PYTHONPATH DG_JIT_CACHE_DIR DJ_JIT_CACHE_DIR',
        'export LD_LIBRARY_PATH=/usr/local/python3.12.13/lib/python3.12/site-packages/torch/lib:/usr/local/python3.12.13/lib/python3.12/site-packages/torch_npu/lib:${LD_LIBRARY_PATH:-}']) + '\n'


def logged(shell, log, timeout):
    with log.open('w') as output:
        p = subprocess.run(['bash', '-lc', shell], stdout=output, stderr=subprocess.STDOUT, timeout=timeout)
    if p.returncode:
        raise RuntimeError(f'Exit {p.returncode}; log={log}')


def offline_compile(source, artifact):
    prior = Path('/deepep-test/allgather-runs/route-allgather-20261204T112030Z')
    metadata = []
    for path in prior.rglob('meta.json'):
        kernel = path.with_name('kernel.asc')
        if kernel.is_file() and 'mega_moe_impl<' in kernel.read_text():
            metadata.append(json.loads(path.read_text()))
    assert metadata, 'Prior target compiler metadata is unavailable'
    meta = metadata[0]
    compiler = Path(meta['compiler_info']['path'])
    linker = Path(meta['compiler_info']['linker_path'])
    assert compiler.name == 'bisheng' and linker.name == 'ld.lld'
    assert str(compiler.resolve()).startswith('/usr/local/Ascend/')
    arch = int(meta['compiler_options']['arch'])
    assert arch > 0
    includes = [word[2:] for word in shlex.split(meta['command']) if word.startswith('-I')]
    # DeepJIT appends toolkit.asc_devkit_include after config.include_dirs.
    # CANN9.3 calls this adv_api; primitive headers are on compiler implicit paths.
    assert includes and Path(includes[-1]).is_dir(), 'Recorded target SDK directory is unavailable'
    sdk = includes[-1]
    results = []
    for timer in (False, True):
        for mode in (False, True):
            directory = artifact / f'offline-timer{int(timer)}-allgather{int(mode)}'
            directory.mkdir()
            code = ('#include <deep_gemm/mega_moe.hpp>\nstatic void __instantiate() {\n'
                    'auto p = reinterpret_cast<void*>(&deep_gemm::mega_moe::mega_moe_impl<'
                    '64,384,1,1024,6,5120,2304,true,0,bfloat16_t,false,'
                    + str(timer).lower() + ',' + str(mode).lower() + '>);\n}\n')
            kernel = directory / 'kernel.asc'
            kernel.write_text(code)
            obj = directory / 'kernel.rel.o'
            binary = directory / 'kernel.o'
            args = [str(compiler), '-O2', f'--npu-arch=dav-{arch}', '--cce-aicore-only',
                    '-mllvm', '-enable-hiipu-vf-loop-unroll', '-mllvm', '-cce-aicore-dcpreload-args=false',
                    '--cce-disable-vf-stack-reserved-ubuf', '-std=c++20',
                    '-I'+str(source/'deep_gemm/include'), '-I'+sdk, str(kernel), '-o', str(obj)]
            link = [str(linker), '-m', 'aicorelinux', '-Ttext', '0', '--no-mmap-output-file',
                    str(obj), '-o', str(binary)]
            logged(setup() + shlex.join(args) + '\n' + shlex.join(link), directory/'compile.log', 240)
            assert binary.is_file() and binary.stat().st_size > 0
            results.append(dict(timer=timer, metadata_allgather=mode, binary_bytes=binary.stat().st_size,
                                binary_sha256=sha(binary.read_bytes()), architecture=arch))
    return results


def build(options):
    commit = options['candidate_commit']
    artifact = SHARE / commit
    artifact.mkdir(parents=True, exist_ok=False)
    data = sys.stdin.buffer.read()
    assert sha(data) == options['archive_sha256']
    (artifact/'candidate-src.tgz').write_bytes(data)
    (artifact/'request.json').write_text(json.dumps(options, indent=2))
    source = Path('/deepep-test/internal-allgather-build') / commit
    source.mkdir(parents=True, exist_ok=False)
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        archive.extractall(source, filter='data')
    shutil.copytree('/deepep-test/ds-e0-build/D1/shim_compat', source/'shim_compat')
    setup_file = source/'setup.py'
    text = setup_file.read_text()
    patched = text.replace('build_include_dirs = [\n', "build_include_dirs = [\n    os.path.join(current_dir, 'shim_compat'),\n", 1)
    assert patched != text
    setup_file.write_text(patched)
    compat = source/'csrc/apis/aclnn.hpp'
    text = compat.read_text()
    patched = text.replace('t_a, t_d, nullptr, zero, false, "full", &ws_size, &executor',
                           't_a, t_d, nullptr, zero, false, "full", 0, &ws_size, &executor', 1)
    assert patched != text
    compat.write_text(patched)
    for test in ('test_megamoe_timer_cpu.py', 'test_megamoe_route_blocks_cpu.py'):
        logged(setup()+f'cd {source}\n{PYTHON} tests/{test}', artifact/(test+'.log'), 60)
        assert 'Ran 4 tests' in (artifact/(test+'.log')).read_text()
    logged(setup() + f'cd {source}\nexport DG_SKIP_BUILD=0 DG_USE_LOCAL_VERSION=0\n'
           + f'{PYTHON} -m pip wheel -v --no-build-isolation --no-deps . -w {artifact}', artifact/'build.log', 900)
    wheels = list(artifact.glob('deep_gemm-*.whl'))
    assert len(wheels) == 1
    wheel = wheels[0]
    manifest = dict(**options, wheel=wheel.name, wheel_sha256=sha(wheel.read_bytes()))
    with zipfile.ZipFile(wheel) as package:
        manifest['runtime_hashes'] = {n.removeprefix('deep_gemm/'):sha(package.read(n))
            for n in package.namelist() if n.startswith('deep_gemm/') and n.endswith(('.py','.hpp','.so'))}
    (artifact/'manifest.json').write_text(json.dumps(manifest, indent=2))
    device = offline_compile(source, artifact)
    result = dict(ok=True, candidate_commit=commit, artifact_directory=str(artifact),
                  wheel=wheel.name, wheel_sha256=manifest['wheel_sha256'], cpu_tests=8,
                  offline_device_compilations=device, npu_work_started=False)
    (artifact/'build-result.json').write_text(json.dumps(result, indent=2))
    return result



def compile_only(options, source=None):
    commit = options['candidate_commit']
    artifact = SHARE / commit
    source = source or Path('/deepep-test/internal-allgather-build') / commit
    assert not (artifact/'build-result.json').exists()
    assert not list(artifact.glob('offline-*')), 'Inspect existing compiler effects before any replay'
    manifest = json.loads((artifact/'manifest.json').read_text())
    wheel = artifact / manifest['wheel']
    assert sha(wheel.read_bytes()) == manifest['wheel_sha256']
    for name, digest in manifest['runtime_hashes'].items():
        if name.startswith('include/') and name.endswith('.hpp'):
            assert sha((source/'deep_gemm'/name).read_bytes()) == digest, name
    for test in ('test_megamoe_timer_cpu.py', 'test_megamoe_route_blocks_cpu.py'):
        text = (artifact/(test+'.log')).read_text()
        assert 'Ran 4 tests' in text and '\nOK' in text
    device = offline_compile(source, artifact)
    result = dict(ok=True, candidate_commit=commit, artifact_directory=str(artifact),
                  wheel=wheel.name, wheel_sha256=manifest['wheel_sha256'], cpu_tests=8,
                  offline_device_compilations=device, npu_work_started=False)
    (artifact/'build-result.json').write_text(json.dumps(result, indent=2))
    return result



def compile_peer(options):
    commit = options['candidate_commit']
    artifact = SHARE / commit
    assert not (artifact/'build-result.json').exists()
    assert not list(artifact.glob('offline-*')), 'Inspect compiler effects before replay'
    data = (artifact/'candidate-src.tgz').read_bytes()
    assert sha(data) == options['archive_sha256']
    source = Path('/deepep-test/internal-allgather-offline') / commit
    source.mkdir(parents=True, exist_ok=False)
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        archive.extractall(source, filter='data')
    return compile_only(options, source)



def compile_prepared_peer(options):
    source = Path('/deepep-test/internal-allgather-offline') / options['candidate_commit']
    assert source.is_dir()
    return compile_only(options, source)



def repackage(options):
    commit = options['candidate_commit']
    artifact = SHARE / commit
    artifact.mkdir(parents=True, exist_ok=False)
    data = sys.stdin.buffer.read()
    assert sha(data) == options['archive_sha256']
    parent = SHARE / options['parent_commit']
    prior = json.loads((parent/'manifest.json').read_text())
    prior_data = (parent/'candidate-src.tgz').read_bytes()
    assert sha(prior_data) == prior['archive_sha256']
    def tree(payload):
        with tarfile.open(fileobj=io.BytesIO(payload)) as package:
            return {m.name: package.extractfile(m).read() for m in package if m.isfile()}
    before, after = tree(prior_data), tree(data)
    assert before.keys() == after.keys()
    changed = [name for name in before if before[name] != after[name]]
    header = 'deep_gemm/include/deep_gemm/comm/mega_moe.hpp'
    assert changed == [header], 'Native extension reuse requires exactly the device header change'
    (artifact/'candidate-src.tgz').write_bytes(data)
    source = Path('/deepep-test/internal-allgather-offline') / commit
    source.mkdir(parents=True, exist_ok=False)
    with tarfile.open(fileobj=io.BytesIO(data)) as package:
        package.extractall(source, filter='data')
    original_wheel = parent / prior['wheel']
    assert sha(original_wheel.read_bytes()) == prior['wheel_sha256']
    with zipfile.ZipFile(original_wheel) as package:
        infos = package.infolist()
        contents = {info.filename:package.read(info.filename) for info in infos}
    native_before = {name:sha(value) for name,value in contents.items() if name.endswith('.so')}
    contents[header] = after[header]
    record = next(name for name in contents if name.endswith('.dist-info/RECORD'))
    rows = io.StringIO(newline='')
    writer = csv.writer(rows, lineterminator='\n')
    for name, value in contents.items():
        writer.writerow((name, '', '') if name == record else
                        (name, 'sha256='+base64.urlsafe_b64encode(hashlib.sha256(value).digest()).rstrip(b'=').decode(), len(value)))
    contents[record] = rows.getvalue().encode()
    wheel = artifact / prior['wheel']
    with zipfile.ZipFile(wheel,'w') as package:
        for info in infos:
            package.writestr(info, contents[info.filename])
    assert native_before == {name:sha(value) for name,value in contents.items() if name.endswith('.so')}
    manifest = dict(**options, wheel=wheel.name, wheel_sha256=sha(wheel.read_bytes()),
                    reused_native_sha256=native_before,
                    runtime_hashes={name.removeprefix('deep_gemm/'):sha(value) for name,value in contents.items()
                                    if name.startswith('deep_gemm/') and name.endswith(('.py','.hpp','.so'))})
    (artifact/'manifest.json').write_text(json.dumps(manifest, indent=2))
    for test in ('test_megamoe_timer_cpu.py', 'test_megamoe_route_blocks_cpu.py'):
        logged(setup()+f'cd {source}\n{PYTHON} tests/{test}', artifact/(test+'.log'), 60)
        assert 'Ran 4 tests' in (artifact/(test+'.log')).read_text()
    result = compile_only(options, source)
    result['reused_native_sha256'] = native_before
    result['changed_runtime_files'] = [header]
    (artifact/'build-result.json').write_text(json.dumps(result, indent=2))
    return result


def diagnose(options):
    root = SHARE / options['candidate_commit']
    result = []
    for path in sorted(root.rglob('*.log')):
        lines = path.read_text(errors='replace').splitlines()
        errors = [line[:500] for line in lines if any(w in line for w in ('error:', 'Error:', 'FAILED', 'AssertionError'))]
        if errors:
            result.append(dict(path=str(path), errors=errors[:8]))
    return dict(ok=True, evidence=result[:6], build_result_exists=(root/'build-result.json').exists(), npu_work_started=False)


if __name__ == '__main__':
    try:
        options = json.loads(sys.argv[2])
        print(json.dumps(globals()[sys.argv[1]](options)))
    except Exception as error:
        print(json.dumps(dict(ok=False, reason=type(error).__name__, detail=str(error)[:400])))
        sys.exit(1)
