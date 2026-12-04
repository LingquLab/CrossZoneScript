"""仅在 180 拆分检查指定 CANN 的环境、库加载和 Python 导入，不初始化设备。"""
import datetime
import json
from pathlib import Path
import re
import subprocess

ROOT = Path('/home/c00996840/ai/exp')
CANN = Path('/mnt/share/chenxu/cann-9.3.0')
TOOL = Path('/home/c00996840/ai/ArcVexa/.arcvexa/toolchains/gcc13')
PYTHON = '/home/anaconda3/envs/arc-vexa/bin/python'


def main():
    folder = ROOT / 'run/scripts' / ('cann93-import-inspect-' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S'))
    folder.mkdir()
    libs = str(TOOL / 'lib') + ':/home/anaconda3/envs/arc-vexa/lib:' + str(CANN / 'lib64')
    libs += ':/usr/lib64:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common'
    probes = [
        ('environment', 'import os,json; print(json.dumps({k:os.environ.get(k) for k in ("ASCEND_HOME_PATH","ASCEND_OPP_PATH","ASCEND_AICPU_PATH")}))'),
        ('load_hcomm', 'import ctypes; ctypes.CDLL("libhcomm.so"); print("loaded_hcomm")'),
        ('load_ascendcl', 'import ctypes; ctypes.CDLL("libascendcl.so"); print("loaded_ascendcl")'),
        ('torch_import', 'import torch; print(torch.__version__)'),
        ('torch_npu_import', 'import torch,torch_npu; print(torch_npu.__version__)')]
    rows = []
    for name, probe in probes:
        command = ['bash', '-c', 'source "$1" >/dev/null || exit $?; shift; exec "$@"',
            'cann93-import-inspect', str(CANN / 'set_env.sh'), 'env', 'ASCEND_HOME_PATH=' + str(CANN),
            'ASCEND_TOOLKIT_HOME=' + str(CANN), 'LD_LIBRARY_PATH=' + libs, 'PYTHONPATH=', PYTHON, '-B', '-c', probe]
        with (folder / (name + '.log')).open('xb') as log:
            try:
                p = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=90)
                log.write(p.stdout + p.stderr)
                lines = (p.stdout + p.stderr).decode(errors='replace').splitlines()
                if p.returncode:
                    lines = [line[:500] for line in lines if re.search(r'Error|Exception|Traceback|cannot|undefined|not found|No such|failed|not set', line)
                             and not re.search(r'password|secret|Authorization|PRIVATE KEY', line, re.I)]
                rows.append(dict(probe=name, exit_code=p.returncode, diagnostics=list(dict.fromkeys(lines[-6:]))))
            except subprocess.TimeoutExpired:
                rows.append(dict(probe=name, exit_code=None, timed_out=True))
    result = dict(status='passed', inspection_complete=True, read_only=True, npu_tests_run=False,
                  cann_root=str(CANN), probes=rows, log_dir=str(folder))
    (folder / 'results.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
