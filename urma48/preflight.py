#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""在既有 Pod 测试环境检查 64 卡占用与编译工具，仅返回有界摘要。"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import shlex
import sys

from pod_common import connect, credentials

REVISION = "6e11dd554e18b42da60a7a94c57da415d38a03e1"


def probe(index):
    row = {"node": index, "ready": False}
    try:
        checker = Path(__file__).with_name("check_npu_status.py").read_text(encoding="utf-8")
        config = {"version": 1, "defaults": {"devices": list(range(8))},
                  "environments": [{"name": "pod", "ssh": "local"}]}
        code = '''import json,os,pathlib,platform,shutil,subprocess
config = CONFIG
p = subprocess.run(['python3','-c',CHECKER,'-'], input=json.dumps(config),
                   capture_output=True,text=True,timeout=35)
occupancy = json.loads(p.stdout)
scripts = [str(p) for p in [pathlib.Path('/usr/local/Ascend/ascend-toolkit/set_env.sh'),
           pathlib.Path('/usr/local/Ascend/cann-9.2.0/set_env.sh')] if p.is_file()]
tools = {name:bool(shutil.which(name)) for name in ('python3','cmake','g++','git','timeout')}
print(json.dumps({'occupancy':occupancy,'occupancy_exit':p.returncode,
    'probe_stderr_bytes':len(p.stderr.encode()),'tools':tools,'architecture':platform.machine(),
    'cann_scripts':scripts,'urma_device_count':len(list(pathlib.Path('/dev').glob('uburma*'))),
    'free_tmp_gib':round(shutil.disk_usage('/tmp').free/1024**3,1)}))
'''.replace('CONFIG', repr(config)).replace('CHECKER', repr(checker))
        with connect(index) as client:
            command = shlex.join(["timeout", "-k", "3", "55", "python3", "-c", code])
            stdin, stdout, stderr = client.exec_command(command, timeout=65)
            stdin.close()
            raw, errors = stdout.read(48000), stderr.read(4096)
            rc = stdout.channel.recv_exit_status()
            if rc or errors:
                row.update(remote_exit=rc, stderr_bytes=len(errors))
                return row
            report = json.loads(raw)
            row.update(report)
            row['ready'] = (report['occupancy_exit'] == 0 and report['probe_stderr_bytes'] == 0
                and all(report['tools'].values()) and bool(report['cann_scripts'])
                and report['urma_device_count'] > 0 and report['free_tmp_gib'] >= 5)
    except Exception as exc:
        row['error_type'] = type(exc).__name__
    return row


def main():
    logging.disable(logging.CRITICAL)
    root = Path.cwd() / 'urma-bench'
    root.mkdir(exist_ok=True)
    # 复用此前已安装的 SSH Python 依赖，不安装新包、不输出凭据。
    prior = Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8'
    sys.path.insert(0, str(prior / 'urma-bench' / 'ssh-deps'))
    try:
        hosts, _, _ = credentials()
        assert len(hosts) == len(set(hosts)) == 8
        with ThreadPoolExecutor(max_workers=8) as pool:
            rows = list(pool.map(probe, range(8)))
        report = {'revision': REVISION, 'case_count': 48,
                  'utc': datetime.now(timezone.utc).isoformat(), 'nodes': rows,
                  'ready': all(row['ready'] for row in rows)}
    except Exception as exc:
        report = {'revision': REVISION, 'ready': False, 'error_type': type(exc).__name__}
    (root / 'first48-preflight.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report), flush=True)
    return 0 if report['ready'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
