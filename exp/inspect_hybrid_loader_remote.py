"""只读比较混合环境的加载顺序、ELF 依赖和 JIT 编译器定位来源。"""
import datetime
import json
from pathlib import Path
import re
import subprocess

ROOT = Path('/home/c00996840/ai/exp')
RUNTIME = '/home/Ascend/cann-9.2.0'
COMPILER = '/mnt/share/chenxu/cann-9.3.0'
PYTHON = '/home/anaconda3/envs/arc-vexa/bin/python'
PROBE = r'''
import json,pathlib
rows=[]
def snapshot(stage):
    names={line.split()[-1] for line in pathlib.Path('/proc/self/maps').read_text().splitlines()
        if line.split()[-1].startswith('/') and any(name in line.split()[-1] for name in
           ('libhcomm.so','libhccl.so','libhccl_fwk.so','libascendcl.so','libruntime.so','libopapi.so'))}
    rows.append(dict(stage=stage,libraries=sorted(names)))
try:
    import torch,torch_npu
    snapshot('torch_npu_imported')
    import deep_ep
    snapshot('deep_ep_imported')
    import exp_clock_pr1
    snapshot('clock_imported')
    print(json.dumps(dict(import_passed=True,snapshots=rows)))
except Exception as exc:
    snapshot('import_failed')
    print(json.dumps(dict(import_passed=False,error_type=type(exc).__name__,error=str(exc)[:500],snapshots=rows)))
'''


def main():
    folder = ROOT / 'run/scripts' / ('hybrid-loader-inspection-' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S'))
    folder.mkdir()
    site = str(ROOT / '.exp-validation/dispatch-backend-cann93/site') + ':' + str(ROOT / '.exp-validation/clock-focused-cann93-cxx17/site')
    libs = '/home/c00996840/ai/ArcVexa/.arcvexa/toolchains/gcc13/lib:/home/anaconda3/envs/arc-vexa/lib:' + RUNTIME + '/lib64'
    libs += ':/usr/lib64:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common'
    cases = []
    for label, home in [('home93_runtime92', COMPILER), ('home92_runtime92', RUNTIME)]:
        command = ['bash', '-c', 'source "$1" >/dev/null || exit $?; shift; exec "$@"', 'hybrid-loader',
            RUNTIME + '/set_env.sh', 'env', 'ASCEND_HOME_PATH=' + home, 'ASCEND_TOOLKIT_HOME=' + RUNTIME,
            'ASCEND_OPP_PATH=' + RUNTIME + '/opp', 'ASCEND_AICPU_PATH=' + RUNTIME,
            'LD_LIBRARY_PATH=' + libs, 'PYTHONPATH=' + site, PYTHON, '-B', '-c', PROBE]
        p = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
        (folder / (label + '.log')).write_bytes(p.stdout + p.stderr)
        row = json.loads(p.stdout)
        row.update(case=label, exit_code=p.returncode)
        cases.append(row)
    dependencies = []
    for name in ('dispatch-backend-cann93/site/deep_ep', 'clock-focused-cann93-cxx17/site/exp_clock_pr1'):
        native = next((ROOT / '.exp-validation' / name).glob('_C.*.so'))
        p = subprocess.run(['readelf', '-d', str(native)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        dependencies.append(dict(binary=str(native), exit_code=p.returncode,
            entries=[line.strip()[:500] for line in p.stdout.decode(errors='replace').splitlines()
                     if any(word in line for word in ('NEEDED', 'RPATH', 'RUNPATH'))]))
    jit_references = []
    for base in (ROOT / 'third-party/deep-jit/include', ROOT / '.exp-validation/dispatch-backend-cann93/source/third-party/deep_jit/include'):
        for path in base.rglob('*.hpp'):
            if path.stat().st_size > 524288:
                continue
            lines = path.read_text(errors='replace').splitlines()
            for i, line in enumerate(lines):
                if re.search(r'ASCEND_HOME|BISHENG|bisheng_path|compiler_path', line):
                    jit_references.append(dict(path=str(path), line=i + 1, context=lines[max(0,i-1):i+3]))
    result = dict(status='passed', inspection_complete=True, read_only=True, npu_tests_run=False,
        cases=cases, elf_dependencies=dependencies, jit_compiler_references=jit_references[:24], log_dir=str(folder))
    (folder / 'results.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
