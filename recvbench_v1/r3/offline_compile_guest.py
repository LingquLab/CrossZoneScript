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

ROOT = Path('/tmp/pr3-recvbench-20261217-ep64-r3')
OLD = Path('/tmp/codex-pr3-fw1-d7a9c0e-ep64-bs256-t1-20261216')
COMMIT = 'a7bd0da602334cb98a2873b79493addd44039d98'
EXPECTED = {'candidate': 'd7ace868eebc432e842a628e1614dd3798e44a8f71a567c701b89b0a96736484',
            'baseline': 'abc58b7a410ecf6033a287330d8fa2ba1a23f4aadfb69e62561c21ed2accb646'}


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
    probe = build / 'readiness-probe'
    probe.mkdir(exist_ok=True)
    probe_source = ROOT / 'candidate/tests/recv_block_bench'
    include = ROOT / 'candidate/deep_gemm/include'
    commands = [
        ('device', [str(cann / 'bin/bisheng'), '-O2', '--npu-arch=dav-3510', '--cce-aicore-only',
            '-mllvm', '-enable-hiipu-vf-loop-unroll', '-mllvm', '-cce-aicore-dcpreload-args=false',
            '--cce-disable-vf-stack-reserved-ubuf', '-std=c++20', '-std=c++17', '-I' + str(include),
            '-I' + str(cann / 'aarch64-linux/asc/include/adv_api'), str(probe_source / 'readiness_probe.asc'),
            '-o', str(probe / 'kernel.rel.o')]),
        ('link', [str(cann / 'bin/ld.lld'), '-m', 'aicorelinux', '-Ttext', '0', '--no-mmap-output-file',
            str(probe / 'kernel.rel.o'), '-o', str(probe / 'kernel.o')]),
        ('host', ['/usr/bin/g++', '-O2', '-std=c++17', '-I' + str(include), '-I' + str(cann / 'aarch64-linux/include'),
            str(probe_source / 'readiness_probe.cpp'), '-L' + str(cann / 'aarch64-linux/lib64'),
            '-Wl,-rpath,' + str(cann / 'aarch64-linux/lib64'), '-lascendcl', '-o', str(probe / 'probe')])]
    for phase, argv in commands:
        receipt = probe / (phase + '.json')
        if receipt.exists():
            assert json.loads(receipt.read_text())['exit'] == 0
            continue
        assert not (probe / (phase + '-started.json')).exists(), 'Probe build effects unknown; inspect first'
        (probe / (phase + '-started.json')).write_text(json.dumps(dict(argv=argv, utc=time.time())))
        p = subprocess.run(argv, cwd=probe, capture_output=True, timeout=240)
        (probe / (phase + '.stdout')).write_bytes(p.stdout)
        (probe / (phase + '.stderr')).write_bytes(p.stderr)
        receipt.write_text(json.dumps(dict(phase=phase, exit=p.returncode, utc=time.time())))
        if p.returncode:
            raise RuntimeError(json.dumps(dict(phase='probe-' + phase, exit=p.returncode,
                error_tail=p.stderr.decode(errors='replace').splitlines()[-6:])))
    result = dict(status='PASS', scope='CANN 9.2.1 offline device compile/link only; no NPU initialization',
        commit=COMMIT, variants=results, root=str(ROOT), readiness_probe_compiled=True, npu_workload_started=False)
    (build / 'result.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result))


if __name__ == '__main__':
    main()
