"""Prepare exactly the native EP16/E384/BS256 URMA-v0 and MTE kernels, without NPU initialization."""
import copy
import hashlib
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile

import cache_tools


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def prepare(task, cann):
    task, cann = Path(task), Path(cann)
    snapshot = task / 'snapshot'
    cache = task / 'jit'
    cache.mkdir(exist_ok=True)
    probe = task / 'workspace.cpp'
    probe.write_text('#include <cassert>\n#include <cstdio>\n'
                     '#include <deep_gemm/layout/mega_moe.hpp>\n'
                     'int main() { using namespace deep_gemm::mega_moe::layout;\n'
                     'constexpr Workspace w{Config{16,384,1,256,6,5120,2304}};\n'
                     'std::printf("%u %llu %u\\n",w.num_max_progress_blocks,'
                     '(unsigned long long)w.num_aligned_bytes,return_batch_width(256)); }\n')
    subprocess.run(['g++', '-std=c++20', '-I' + str(snapshot / 'deep_gemm/include'),
                    str(probe), '-o', str(task / 'workspace')], check=True, timeout=40)
    progress, workspace_bytes, batch_rows = map(int, subprocess.check_output([str(task / 'workspace')], text=True).split())
    assert batch_rows == 4
    generator = (snapshot / 'csrc/jit_kernels/mega_moe.hpp').read_text()
    templates = re.findall(r'std::format\(R"\((.*?)\)"', generator, re.S)
    assert len(templates) == 1 and 'DEEP_GEMM_PACKED_COMBINE {}' in templates[0]
    version = re.search(r"__version__\s*=\s*['\"]([^'\"]+)", (snapshot / 'deep_gemm/__init__.py').read_text())[1]
    info = cache_tools.compiler_info(cann)
    config = {'python_library_root': str(snapshot / 'deep_gemm'), 'extra_signature': version,
              'include_dirs': [str(snapshot / 'deep_gemm/include')], 'include_prefixes': ['deep_gemm/']}
    options = {'optimize_level': '2', 'arch': 3510, 'debug_info': False, 'dump_asm': False,
               'bisheng_flags': ['--cce-aicore-only', '-mllvm', '-enable-hiipu-vf-loop-unroll',
                                 '-mllvm', '-cce-aicore-dcpreload-args=false'],
               'linker_flags': ['-m', 'aicorelinux', '-Ttext', '0', '--no-mmap-output-file'],
               'extra_bisheng_flags': ['--cce-disable-vf-stack-reserved-ubuf', '-std=c++20'],
               'extra_linker_flags': []}
    entries = []
    for urma in (True, False):
        source = templates[0].format(int(urma), int(urma), 16, 384, 1, 256, 6, 5120, 2304,
                                     'true', progress, 'bfloat16_t', 'false', 'false', 0, 'false')
        current = copy.deepcopy(options)
        if urma:
            current['extra_bisheng_flags'].append('-std=c++17')
        meta = {'compiler_info': info, 'config': config, 'compiler_options': current}
        key = cache_tools.cache_key(source, meta)
        entry = 'mega_moe.' + key
        final = cache / 'cache' / entry
        final.parent.mkdir(exist_ok=True)
        if not (final / '.committed').is_file():
            temporary = Path(tempfile.mkdtemp(prefix='offline-', dir=cache))
            (temporary / 'kernel.asc').write_text(source)
            cf, lf = cache_tools.flags(current)
            commands = [[info['path'], *cf, '-I' + str(snapshot / 'deep_gemm/include'),
                         '-I' + str(cann / 'aarch64-linux/asc/include/adv_api'),
                         str(temporary / 'kernel.asc'), '-o', str(temporary / 'kernel.rel.o')],
                        [info['linker_path'], *lf, str(temporary / 'kernel.rel.o'), '-o', str(temporary / 'kernel.o')]]
            with (temporary / 'build.log').open('w') as log:
                for argv in commands:
                    log.write(shlex.join(argv) + '\n'); log.flush()
                    result = subprocess.run(argv, stdout=log, stderr=subprocess.STDOUT, timeout=180)
                    assert result.returncode == 0, f'offline kernel failed: {temporary}/build.log'
            meta['command'] = ' && '.join(shlex.join(c) for c in commands)
            (temporary / 'meta.json').write_text(json.dumps(meta, indent=2))
            (temporary / 'kernel.rel.o').unlink()
            (temporary / '.committed').touch()
            temporary.rename(final)
        entries.append({'entry': entry, 'combine_urma': urma, 'packed_combine': urma,
                        'sha256': sha(final / 'kernel.o')})
    runtime = cache_tools.make_guard(cann, cache)
    guard = subprocess.run([str(runtime / 'bin/bisheng'), '--cce-aicore-only'], capture_output=True)
    assert guard.returncode == 78
    extension = next((snapshot / 'deep_gemm').glob('_C*.so'))
    manifest = {'snapshot': str(snapshot), 'extension_sha256': sha(extension), 'compiler_info': info,
                'entries': entries, 'runtime_cann': str(runtime), 'npu_initialized': False,
                'world': 16, 'bs': 256, 'num_experts': 384, 'workspace_progress_blocks': progress, 'workspace_bytes': workspace_bytes,
                'batch_rows': batch_rows, 'runtime_compile_guard_verified': True}
    (cache / 'prepared.json').write_text(json.dumps(manifest, indent=2))
    return manifest


if __name__ == '__main__':
    print(json.dumps(prepare(sys.argv[1], sys.argv[2])))
