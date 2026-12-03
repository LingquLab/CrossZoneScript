"""刷新已锁定的子模块并收集两台绿区服务器的构建环境。"""
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
import sys


def main():
    base = Path.cwd()
    scripts = Path(__file__).resolve().parent
    context = json.loads((base/'arcvexa-green-deploy-context.json').read_text())
    assert context['source'] == 'D:\\cross_zone\\ArcVexa'
    assert context['hosts'] == ['141.62.19.18','141.62.19.63']
    source = Path(context['source'])
    environment = dict(os.environ,GIT_TERMINAL_PROMPT='0',GCM_INTERACTIVE='never',GIT_LFS_SKIP_SMUDGE='1')
    git = ['git','-c','filter.lfs.process=','-c','filter.lfs.smudge=','-c','filter.lfs.required=false']
    with (base/'arcvexa-green-inventory-driver.log').open('wb') as log:
        for location,revision in ((source/'third_party/SimAI','00a5e10b7f82c824f2e9937ce33e55830bd43f93'),
                                  (source/'third_party/SimAI/aicb','9f35f09c63c17043e5d504c3018a962674fd0f56')):
            status = subprocess.check_output(git+['status','--porcelain'],cwd=location,env=environment,stderr=log)
            assert not status.strip()
            subprocess.run(git+['fetch','--depth','1','origin','codex/aicb-traffic-pattern-adaptation'],cwd=location,env=environment,
                           stdout=log,stderr=log,timeout=120,check=True)
            actual = subprocess.check_output(git+['rev-parse','FETCH_HEAD'],cwd=location,env=environment,stderr=log).decode().strip()
            assert actual == revision, 'upstream_revision_changed_since_blue_review'
        transferred = {path.name:path.read_text(encoding='utf-8') for path in (scripts/'diagnostics').iterdir() if path.is_file()}
        code = 'TRANSFERRED_TOOLS = '+repr(transferred)+'\n'+(scripts/'inventory_remote.py').read_text(encoding='utf-8')

        def inspect(host):
            command = [context['ssh'],'-i',context['private_key_path'],'-o','IdentitiesOnly=yes','-o','BatchMode=yes',
                       '-o','ConnectTimeout=15','-o','StrictHostKeyChecking=accept-new','root@'+host,'python3 -']
            with (base/('arcvexa-green-inventory-'+host+'.log')).open('wb') as host_log:
                result = subprocess.run(command,input=code.encode('utf-8'),stdout=subprocess.PIPE,stderr=host_log,
                                        timeout=420,env=environment,check=True)
            return dict(host=host,**json.loads(result.stdout))

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(inspect,context['hosts']))
    report = dict(submodules_refreshed=True,simai_commit='00a5e10b7f82c824f2e9937ce33e55830bd43f93',
                  aicb_commit='9f35f09c63c17043e5d504c3018a962674fd0f56',hosts=results)
    (base/'arcvexa-green-inventory.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(json.dumps(dict(stage='inventory',error_type=type(exc).__name__,exit_code=getattr(exc,'returncode',None),logs_saved_locally=True)),file=sys.stderr)
        raise SystemExit(1)
