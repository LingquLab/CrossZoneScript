"""在既有验证目录内构建环境随附的官方 AllToAll 测试，不启动 NPU 作业。"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


root = Path(sys.argv[1]).resolve()
manifest = json.loads((root / 'manifest.json').read_text())
assert manifest['candidate_revision'] == 'df06465be776010e54add4ae13274900dbb2c3b4'
toolkit = Path('/usr/local/Ascend/ascend-toolkit/latest').resolve()
candidates = [toolkit / 'tools/hccl_test', toolkit / 'aarch64-linux/tools/hccl_test']
sources = [p for p in candidates if (p / 'Makefile').is_file()]
if not sources:
    print(json.dumps({'status': 'missing_installed_source', 'toolkit': str(toolkit),
                      'checked': [str(p) for p in candidates], 'npu_tests_started': False}))
    raise SystemExit(0)
work = root / 'hccl-compare'
work.mkdir(exist_ok=True)
source = work / 'official-source'
assert not source.exists(), 'Inspect prior preparation before rebuilding'
shutil.copytree(sources[0], source, symlinks=False)
makefile_sha = hashlib.sha256((source / 'Makefile').read_bytes()).hexdigest()
command = ['nice', '-n', '15', 'make', '-C', str(source), '-j2', 'alltoall_test',
           'MPI_HOME=/usr/local/openmpi', 'ASCEND_DIR=' + str(toolkit)]
with (work / 'build.log').open('wb') as log:
    result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=300)
if result.returncode:
    lines = (work / 'build.log').read_text(errors='replace').splitlines()
    selected = [x for x in lines if any(word in x.lower() for word in ('error:', 'no rule', 'not found', 'fatal'))]
    print(json.dumps({'status': 'build_failed', 'exit': result.returncode,
                      'diagnostic': selected[-8:], 'log': str(work / 'build.log'),
                      'npu_tests_started': False}))
    raise SystemExit(0)
binaries = [p for p in (source / 'bin/alltoall_test', source / 'alltoall_test')
            if p.is_file() and os.access(p, os.X_OK)]
assert len(binaries) == 1
binary = binaries[0]
help_result = subprocess.run([str(binary), '--help'], capture_output=True, text=True, timeout=15)
result = {'status': 'built', 'binary': str(binary),
          'binary_sha256': hashlib.sha256(binary.read_bytes()).hexdigest(),
          'installed_source': str(sources[0]), 'makefile_sha256': makefile_sha,
          'toolkit': str(toolkit), 'build_command': command,
          'help_exit': help_result.returncode, 'help': (help_result.stdout + help_result.stderr)[:14000],
          'npu_tests_started': False}
(work / 'preparation.json').write_text(json.dumps(result, indent=2) + '\n')
print(json.dumps(result))
