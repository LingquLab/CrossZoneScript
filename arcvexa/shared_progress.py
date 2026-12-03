"""查询两台机器的共享环境任务进度，仅返回有界状态和日志短摘录。"""
import concurrent.futures
import json
from pathlib import Path
import subprocess
import sys


def main():
    base=Path.cwd()
    context=json.loads((base/'arcvexa-green-deploy-context.json').read_text())
    assert set(context['hosts'])=={'141.62.19.18','141.62.19.63'}
    code=Path(__file__).with_name('shared_progress_remote.py').read_bytes()
    def inspect(host):
        command=[context['ssh'],'-i',context['private_key_path'],'-o','IdentitiesOnly=yes','-o','BatchMode=yes',
                 '-o','ConnectTimeout=15','root@'+host,'/usr/bin/python3.11 -B -']
        with (base/('green-shared-progress-'+host+'.log')).open('wb') as log:
            p=subprocess.run(command,input=code,stdout=subprocess.PIPE,stderr=log,timeout=90)
        assert p.returncode==0,'remote_progress_inspection_failed'
        return dict(host=host,**json.loads(p.stdout))
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(inspect,context['hosts']))
    report=dict(hosts=results)
    saved=base/'green-shared-mc2-results.json'
    if saved.is_file():
        try:
            prior=json.loads(saved.read_text())
            report['mc2_driver_results']=[{key:item[key] for key in ('host','status','failed_stage','npu_smoke_passed','cleanup') if key in item} for item in prior['hosts']]
        except json.JSONDecodeError:
            report['mc2_driver_result_being_written']=True
    (base/'green-shared-progress-results.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report))


if __name__=='__main__':
    try:
        main()
    except Exception as exc:
        print(json.dumps(dict(stage='shared_progress',error_type=type(exc).__name__,logs_saved_locally=True)),file=sys.stderr)
        raise SystemExit(1)
