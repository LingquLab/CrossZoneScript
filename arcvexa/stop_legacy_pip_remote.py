"""仅停止已确认属于旧 MC2 venv 的 pip 进程，不触碰共享 Conda 或 NPU 任务。"""
import importlib.metadata
import json
import os
from pathlib import Path
import signal
import sys
import time


def identity(pid, python):
    path=Path('/proc')/str(pid)
    try:
        args=path.joinpath('cmdline').read_bytes().decode(errors='replace').split('\0')
        status=path.joinpath('status').read_text()
    except FileNotFoundError:
        return 'gone'
    if '\nState:\tZ' in status:
        return 'exited'
    return 'owned_legacy_pip' if str(python) in args and 'pip' in args and 'install' in args else 'different_process'


def main():
    pid=int(sys.argv[1])
    assert pid>1
    root=Path('/home/c00996840/ai/ArcVexa')
    legacy=root/'.arcvexa/envs/mc2'
    python=legacy/'bin/python'
    before=identity(pid,python)
    result=dict(legacy_pid=pid,initial_identity=before,signal_sent=False,npu_workload_started=False,
                shared_environment_modified=False,completed_download_cache_preserved=True)
    if before=='owned_legacy_pip':
        # 发送信号前再核对身份，只处理给定 PID；不对进程名或所有 Python 进程操作。
        assert identity(pid,python)=='owned_legacy_pip'
        try:
            os.kill(pid,signal.SIGTERM)
            result['signal_sent']=True
        except ProcessLookupError:
            pass
        deadline=time.monotonic()+30
        while identity(pid,python)=='owned_legacy_pip' and time.monotonic()<deadline:
            time.sleep(1)
    result['final_identity']=identity(pid,python)
    remaining=[]
    for path in Path('/proc').iterdir():
        if not path.name.isdigit():
            continue
        try:
            args=path.joinpath('cmdline').read_bytes().decode(errors='replace').split('\0')
            if str(python) in args and '\nState:\tZ' not in path.joinpath('status').read_text():
                remaining.append(int(path.name))
        except FileNotFoundError:
            pass
    result['remaining_legacy_env_pids']=remaining
    wanted={'torch','torch-npu','numpy','pip'}
    result['legacy_packages']={d.metadata['Name']:d.version for d in importlib.metadata.distributions(
        path=[str(legacy/'lib/python3.11/site-packages')]) if d.metadata['Name'].lower().replace('_','-') in wanted}
    result['status']='passed' if not remaining else 'failed'
    (root/'run/scripts/green-legacy-pip-stop-result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result))
    return 0 if result['status']=='passed' else 1


if __name__=='__main__':
    raise SystemExit(main())
