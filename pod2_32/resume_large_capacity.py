"""构建四机隔离的 Host 注册入口，复用 BS512 并续跑 BS1024。"""
import json
from pathlib import Path
import shlex
import shutil
import subprocess as sp

import large_randomshift
import randomshift


def main():
    source = Path(__file__).with_name('node_capacity.py').read_text(encoding='utf-8')
    remote = 'import json,pathlib,shlex,subprocess as sp,concurrent.futures as cf\n'
    remote += 'source=' + repr(source) + '\nopts=' + repr(randomshift.OPTS) + '\n'
    remote += '''def one(node):
 log=pathlib.Path('/home/cyj/combine32-compare/randomshift1215large')/('node'+str(node)+'-capacity-setup.log')
 try:
  result=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c '+shlex.quote("import sys;exec(compile(sys.stdin.read(),'<node-capacity>','exec'))")],input=source,capture_output=True,text=True,timeout=1020)
  log.write_text(result.stdout+'\\n'+result.stderr)
  rows=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
  return dict(node=node,exit_code=result.returncode,results=rows)
 except Exception as error:
  return dict(node=node,exit_code=1,error=type(error).__name__)
with cf.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(one,(65,66,67,68)))
print(json.dumps(dict(stage='CAPACITY_SETUP',nodes=rows)),flush=True)
raise SystemExit(0 if all(row['exit_code']==0 for row in rows) else 1)
'''
    ssh = shutil.which('ssh.exe') or shutil.which('ssh')
    base = [ssh, '-i', 'C:/Users/c00838614/.ssh/codex_tilexr_ep_demo_ed25519', '-p', '8120', *randomshift.OPTS, 'root@7.221.134.132']
    result = sp.run([*base, 'python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')],
        input=remote, capture_output=True, text=True, timeout=1050)
    (randomshift.OUTPUT / 'capacity-setup-relay.log').write_text(result.stdout+'\n'+result.stderr, encoding='utf-8')
    rows = [json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
    assert len(rows) == 1 and len(rows[0]['nodes']) == 4, 'INVALID_CAPACITY_RECEIPT'
    print(json.dumps(rows[0]), flush=True)
    if result.returncode:
        import sys
        for row in rows[0]['nodes']:
            if row['exit_code']:
                print('CAPACITY_SETUP_FAILED', row['node'], str(row.get('results', row.get('error')))[:450], file=sys.stderr)
        return 1
    return large_randomshift.main()


if __name__ == '__main__':
    raise SystemExit(main())
