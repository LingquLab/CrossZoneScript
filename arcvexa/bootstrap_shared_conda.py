"""等待旧 MC2 验证收尾，部署共享环境版本并准备两台机器的 Conda。"""
import concurrent.futures
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import time

from deploy_green import main as deploy_platform


def main():
    base=Path.cwd()
    context=json.loads((base/'arcvexa-green-deploy-context.json').read_text())
    assert set(context['hosts'])=={'141.62.19.18','141.62.19.63'}
    deadline=time.monotonic()+600
    while True:
        try:
            prior=json.loads((base/'arcvexa-mc2-bootstrap-results.json').read_text())
        except (FileNotFoundError,json.JSONDecodeError):
            prior=None
        if (prior and prior['commit']=='fb81ed926c929cc4ab269bee4c4e3692adc800fc'
                and {item['host'] for item in prior['hosts']}==set(context['hosts'])
                and all(item.get('installation_resumed') for item in prior['hosts'])):
            assert all(item.get('ssh_exit_code') in (0,1) and item.get('status') in ('passed','failed') for item in prior['hosts'])
            break
        if time.monotonic()>=deadline:
            raise RuntimeError('prior_mc2_task_not_finished_no_source_or_environment_changes_started')
        time.sleep(5)
    # 结果文件是 driver 收齐两台 SSH 返回后写入的；再核对目标上没有遗留的本轮进程。
    preflight="""import json,pathlib
root='/home/c00996840/ai/ArcVexa'
pids=[]
for path in pathlib.Path('/proc').iterdir():
 if not path.name.isdigit(): continue
 try:
  args=path.joinpath('cmdline').read_bytes().decode(errors='replace').split('\\0')
  if any(root in arg or arg=='--resume-install-pid' for arg in args): pids.append(int(path.name))
 except OSError: pass
print(json.dumps(dict(prior_processes_stopped=not pids,active_project_pids=pids)))
"""
    def remote(host,code,timeout):
        command=[context['ssh'],'-i',context['private_key_path'],'-o','IdentitiesOnly=yes','-o','BatchMode=yes',
                 '-o','ConnectTimeout=15','root@'+host,'/usr/bin/python3.11 -B -']
        with (base/('green-shared-conda-'+host+'.log')).open('ab') as log:
            p=subprocess.run(command,input=code.encode(),stdout=subprocess.PIPE,stderr=log,timeout=timeout)
        assert p.stdout,'remote_result_missing'
        result=json.loads(p.stdout)
        result['ssh_exit_code']=p.returncode
        return dict(host=host,**result)
    for host in context['hosts']:
        check=remote(host,preflight,60)
        assert check['ssh_exit_code']==0
        if not check['prior_processes_stopped']:
            raise RuntimeError('prior_project_processes_still_running_no_source_or_environment_changes_started')
    output=io.StringIO()
    with contextlib.redirect_stdout(output):
        deploy_platform()
    deployment=json.loads(output.getvalue())
    code=Path(__file__).with_name('bootstrap_shared_conda_remote.py').read_text(encoding='utf-8')
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda host:remote(host,code,2000),context['hosts']))
    report=dict(platform_deployment=deployment,prior_mc2=[dict(host=item['host'],status=item['status'],
                failed_stage=item.get('failed_stage'),npu_smoke_passed=item.get('npu_smoke_passed'),cleanup=item.get('cleanup'))
                for item in prior['hosts']],hosts=results)
    (base/'green-shared-conda-results.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    if not all(item['status']=='passed' and item['ssh_exit_code']==0 for item in results):
        print(json.dumps(report),file=sys.stderr)
        return 1
    print(json.dumps(report))
    return 0


if __name__=='__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps(dict(stage='shared_conda_driver',error_type=type(exc).__name__,
                              reason=str(exc) if isinstance(exc,RuntimeError) else None,logs_saved_locally=True)),file=sys.stderr)
        raise SystemExit(1)
