"""Compile both receive variants from pinned headers without initializing an NPU."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import time

ROOT = Path('/tmp/pr3-recvbench-20261217-ep64-r8')
OLD = Path('/tmp/codex-pr3-fw1-d7a9c0e-ep64-bs256-t1-20261216')
COMMIT = '64968df49582cbf2941121a5660bd6f46627250a'
EXPECTED = {'candidate': 'a0862abda19dc9157aecfafdcb8bea32770964f5d320f491b025fd80c2947bc2',
            'baseline': 'f6f789f6f9341c4b5d53febd78cb447d1de7111925d25fd539a5a8e18b9c45ca'}


def digest(include):
    h = hashlib.sha256()
    files = sorted(include.rglob('*.hpp'))
    assert len(files) == 60
    for p in files:
        h.update(p.relative_to(include).as_posix().encode() + bytes([0]))
        h.update(p.read_bytes())
    return h.hexdigest()


def main():
    ROOT.mkdir(exist_ok=True)
    build = ROOT / 'build'
    build.mkdir(exist_ok=True)
    (ROOT / 'tmp').mkdir(exist_ok=True)
    policy_root = Path('/tmp/pr3-metadata-probe-20261217-v5')
    policy_proof = json.loads((policy_root / 'run-result.json').read_text())
    assert policy_proof['commit'] == '0d6a3da5497d6090e32cad34795255a4de16cd3c'
    assert policy_proof['status'] == 'OBSERVED' and policy_proof['trials_per_configuration'] == 32
    by_policy = {item['load_policy']: item for item in policy_proof['configurations']}
    assert set(by_policy) == {0, 1, 2} and by_policy[0]['failures'] > 0
    assert all(by_policy[mode]['failures'] == 0 and by_policy[mode]['published_round'] == 32 for mode in (1, 2))
    policy_build = json.loads((policy_root / 'build-result.json').read_text())
    assert policy_build['commit'] == policy_proof['commit']
    policy_proof['probe_kernel_sha256'] = policy_build['kernel_sha256']
    (build / 'read-policy-probe.json').write_text(json.dumps(policy_proof, indent=2))
    os.environ['TMPDIR'] = str(ROOT / 'tmp')
    raw = sys.stdin.buffer.read()
    archive_sha = hashlib.sha256(raw).hexdigest()
    identity = build / 'source-ready.json'
    if identity.exists():
        saved = json.loads(identity.read_text())
        assert saved['commit'] == COMMIT and saved['archive_sha256'] == archive_sha
        for variant in EXPECTED:
            assert digest(ROOT / variant / 'deep_gemm/include') == EXPECTED[variant]
    else:
        candidate = ROOT / 'candidate'
        baseline = ROOT / 'baseline'
        assert not candidate.exists() and not baseline.exists(), 'Incomplete staging; inspect before recovery'
        base = OLD / 'DeepGEMM-Ascend-recv-v5-candidate'
        assert digest(base / 'deep_gemm/include') == 'c40518fe5d9242b4ae821d7b0b4072f654a5bd1ec7fd422e71de4f00f3d1e4d0'
        shutil.copytree(base, candidate, ignore=shutil.ignore_patterns('.git', '__pycache__', 'build', '.cache'))
        with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
            members = archive.getmembers()
            files = [m for m in members if m.isfile()]
            assert len(files) == 63 and all((m.name.startswith('deep_gemm/include/') and m.name.endswith('.hpp') or
                m.name in ['tests/recv_block_bench/readiness_probe.' + suffix for suffix in ('hpp','asc','cpp')])
                and '..' not in Path(m.name).parts for m in files)
            for member in files:
                target = candidate / member.name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(archive.extractfile(member).read())
        assert digest(candidate / 'deep_gemm/include') == EXPECTED['candidate']
        shutil.copytree(candidate, baseline)
        header = baseline / 'deep_gemm/include/deep_gemm/ep64_dispatch/mega_moe.hpp'
        text = header.read_text()
        token = '#define DEEP_GEMM_DISPATCH_CONTIGUOUS_RECV 1'
        assert text.count(token) == 1
        header.write_text(text.replace(token, '#define DEEP_GEMM_DISPATCH_CONTIGUOUS_RECV 0'))
        assert digest(baseline / 'deep_gemm/include') == EXPECTED['baseline']
        extension = candidate / 'deep_gemm/_C.cpython-312-aarch64-linux-gnu.so'
        assert hashlib.sha256(extension.read_bytes()).hexdigest() == 'f3b1e5a82ee643f5f55179637e541e20634ad3f4e37fa030053f1ca11ce86d5d'
        compatibility = candidate / 'csrc/apis/aclnn.hpp'
        assert hashlib.sha256(compatibility.read_bytes()).hexdigest() == 'b1e24c2c31e67887dba4adc274bd8298ce25384c3ee35bfbb973058f8b161825'
        saved = dict(commit=COMMIT, base_revision='5acbd76447fd6e7380fe79923ab28ee60c6e89c0',
            archive_sha256=archive_sha, headers_sha256=EXPECTED,
            host_extension_sha256=hashlib.sha256(extension.read_bytes()).hexdigest(),
            host_compatibility='Retained explicit unsupported-SYRK guard; unchanged host ABI, timer v5',
            npu_workload_started=False)
        identity.write_text(json.dumps(saved, indent=2))
    source_receipt = build / 'template.json'
    if source_receipt.exists():
        template = json.loads(source_receipt.read_text())
        source = Path(template['source'])
        assert hashlib.sha256(source.read_bytes()).hexdigest() == template['sha256']
    else:
        matches = []
        for p in sorted((OLD / 'jit').rglob('kernel.asc')):
            text = p.read_text()
            compact = re.sub(r'\s+', '', text)
            if 'ep64_dispatch::mega_moe_impl<64,384,1,256,6,5120,2304,' not in compact:
                continue
            if not re.search(r'#define\s+DEEP_GEMM_DISPATCH_TIMER\s+1\b', text):
                continue
            if not re.search(r'#define\s+DEEP_GEMM_COMBINE_TILEXR\s+1\b', text):
                continue
            meta = json.loads((p.parent / 'meta.json').read_text())
            arch = int(meta['compiler_options']['arch'])
            assert arch == 3510
            matches.append((p, arch))
        assert matches, 'Qualified EP64 full-URMA timer kernel template not found'
        source, arch = matches[0]
        template = dict(source=str(source), sha256=hashlib.sha256(source.read_bytes()).hexdigest(), arch=arch)
        source_receipt.write_text(json.dumps(template))
    cann = Path('/usr/local/Ascend/cann-9.2.1')
    results = {}
    for variant in ('candidate', 'baseline'):
        out = build / variant
        out.mkdir(exist_ok=True)
        source = out / 'kernel.asc'
        text = Path(template['source']).read_text()
        text = re.sub(r'^#define\s+DEEP_GEMM_DISPATCH_CONTIGUOUS_RECV\s+[01]\s*$', '', text, flags=re.M)
        text = '#define DEEP_GEMM_DISPATCH_CONTIGUOUS_RECV ' + ('1' if variant == 'candidate' else '0') + '\n' + text
        if source.exists():
            assert source.read_text() == text
        else:
            source.write_text(text)
        command = [str(cann / 'bin/bisheng'), '-O2', '--npu-arch=dav-3510', '--cce-aicore-only',
            '-mllvm', '-enable-hiipu-vf-loop-unroll', '-mllvm', '-cce-aicore-dcpreload-args=false',
            '--cce-disable-vf-stack-reserved-ubuf', '-std=c++20', '-std=c++17',
            '-I' + str(ROOT / variant / 'deep_gemm/include'), '-I' + str(OLD / 'TileXR/include'),
            '-I' + str(cann / 'aarch64-linux/asc/include/adv_api'), str(source), '-o', str(out / 'kernel.rel.o')]
        link = [str(cann / 'bin/ld.lld'), '-m', 'aicorelinux', '-Ttext', '0', '--no-mmap-output-file',
            str(out / 'kernel.rel.o'), '-o', str(out / 'kernel.o')]
        for phase, argv in (('compile', command), ('link', link)):
            receipt = out / (phase + '.json')
            if receipt.exists():
                assert json.loads(receipt.read_text())['exit'] == 0, 'Prior failure; inspect saved diagnostics'
                continue
            assert not (out / (phase + '-started.json')).exists(), 'Prior phase effects unknown; inspect first'
            (out / (phase + '-started.json')).write_text(json.dumps(dict(argv=argv, utc=time.time())))
            p = subprocess.run(argv, cwd=out, capture_output=True, timeout=240)
            (out / (phase + '.stdout')).write_bytes(p.stdout)
            (out / (phase + '.stderr')).write_bytes(p.stderr)
            result = dict(variant=variant, phase=phase, exit=p.returncode, utc=time.time(), npu_workload_started=False)
            receipt.write_text(json.dumps(result))
            if p.returncode:
                raise RuntimeError(json.dumps(dict(result, error_tail=p.stderr.decode(errors='replace').splitlines()[-6:])))
        object_path = out / 'kernel.o'
        assert object_path.read_bytes()[:4] == b'\x7fELF'
        results[variant] = dict(headers_sha256=digest(ROOT / variant / 'deep_gemm/include'),
            object_sha256=hashlib.sha256(object_path.read_bytes()).hexdigest(), object_bytes=object_path.stat().st_size)
    previous = Path('/tmp/pr3-recvbench-20261217-ep64-r3')
    proof = json.loads((previous / 'build/readiness-probe/run-result.json').read_text())
    assert proof['status'] == 'PASS' and proof['fixed_epoch_rows'] == [7, 7]
    assert proof['source_commit'] == 'a7bd0da602334cb98a2873b79493addd44039d98'
    include = ROOT / 'candidate/deep_gemm/include'
    for path in include.rglob('*.hpp'):
        rel = path.relative_to(include)
        if rel.as_posix() != 'deep_gemm/ep64_dispatch/mega_moe.hpp':
            assert path.read_bytes() == (previous / 'candidate/deep_gemm/include' / rel).read_bytes()
    for suffix in ('hpp', 'asc', 'cpp'):
        rel = Path('tests/recv_block_bench/readiness_probe.' + suffix)
        assert (ROOT / 'candidate' / rel).read_bytes() == (previous / 'candidate' / rel).read_bytes()
    probe = build / 'readiness-probe'
    probe.mkdir(exist_ok=True)
    (probe / 'run-result.json').write_text(json.dumps(proof, indent=2))
    result = dict(status='PASS', scope='CANN 9.2.1 offline device compile/link only; no NPU initialization',
        commit=COMMIT, variants=results, root=str(ROOT), readiness_probe_reused_from=proof['source_commit'], npu_workload_started=False)
    (build / 'result.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result))


if __name__ == '__main__':
    main()
