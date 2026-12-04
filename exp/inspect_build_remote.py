"""只读核对首次构建结果、相关进程与已知 CANN 安装根。"""
import json
from pathlib import Path
import subprocess

ROOT = Path('/home/c00996840/ai/exp')
receipt = json.loads((ROOT / 'run/scripts/pr1-build-result.json').read_text())
assert receipt['status'] == 'failed' and receipt['failed_stage'] == 'build_wheel'
assert receipt['commit'] == '1f4270483ebff5553207bbd819223aee625cec85'
roots = {Path('/home/Ascend/cann-9.2.0'), Path('/usr/local/Ascend/cann-9.2.0'),
         Path('/home/00949074/cann/cann-9.1.T560')}
for parent in (Path('/home/Ascend'), Path('/usr/local/Ascend'), Path('/home/00949074/cann')):
    if parent.is_dir():
        roots.update(p for p in parent.glob('cann-*') if p.is_dir())
        toolkit = parent / 'ascend-toolkit'
        if toolkit.is_dir():
            roots.update(p for p in toolkit.iterdir() if p.is_dir())
installations = []
for root in sorted(roots):
    if not root.is_dir():
        continue
    candidates = [root / p for p in ('include/aclnnop/aclnn_gemm_syrk.h',
                  'aarch64-linux/include/aclnnop/aclnn_gemm_syrk.h',
                  'opp/built-in/op_api/include/aclnnop/aclnn_gemm_syrk.h')]
    versions = []
    for relative in ('version.cfg', 'version.info', 'hccl/version.info',
                     'aarch64-linux/hccl/version.info', 'aarch64-linux/hcomm/version.info'):
        path = root / relative
        if path.is_file() and path.stat().st_size < 65536:
            versions.extend(line for line in path.read_text(errors='replace').splitlines()
                            if line.startswith(('Version=', 'timestamp=', 'version=')))
    installations.append(dict(root=str(root), syrk_headers=[str(p) for p in candidates if p.is_file()],
                              versions=list(dict.fromkeys(versions))[:6],
                              bisheng=(root / 'bin/bisheng').is_file()))
processes = subprocess.run(['ps', '-eo', 'pid=,args='], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
assert processes.returncode == 0
active = [int(line.strip().split(None, 1)[0]) for line in processes.stdout.decode().splitlines()
          if str(ROOT) in line and any(word in line for word in ('pip wheel', 'setup.py', 'cc1plus', 'build_ext'))]
deps = ROOT / '.exp-validation/deps'
report = dict(inspection_complete=True, read_only=True, prior_status=receipt['status'],
              prior_stage=receipt['failed_stage'], active_build_pids=active,
              wheels=[p.name for p in (ROOT / '.exp-validation/wheels').glob('*.whl')],
              isolated_build_dependencies=dict(tree_sitter=(deps / 'tree_sitter').is_dir(),
                                               tree_sitter_cpp=(deps / 'tree_sitter_cpp').is_dir()),
              installations=installations, npu_tests_run=False)
print(json.dumps(report))
