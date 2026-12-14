"""从绿区下载的基线归档部署四机；所有 Linux 写入限定 /home/cyj。"""
import argparse
import concurrent.futures as cf
import hashlib
import json
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tarfile


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path)
    parser.parse_args()
    stage = Path('D:/1-code/261209_mega/sentinel32-compare')
    original = stage / 'original-2e382568.tar'
    with original.open('rb') as stream:
        assert hashlib.file_digest(stream, 'sha256').hexdigest() == '33d4cc4172284be6020c38a2c4cfce4300d0de694b1caac4b6ddf5cd238d4b5f'
    bundle = stage / 'build-recipe.tar'
    with tarfile.open(bundle, 'w') as tar:
        tar.add(original, arcname=original.name)
        tar.add(Path(__file__).with_name('node_build.py'), arcname='node_build.py')
    extract = '''import pathlib,sys,tarfile
root=pathlib.Path('/home/cyj/combine32-compare/recipe')
root.mkdir(parents=True,exist_ok=True)
with tarfile.open(fileobj=sys.stdin.buffer,mode='r|') as tar:
 for member in tar:
  assert member.isfile() and member.name in ('original-2e382568.tar','node_build.py')
  with tar.extractfile(member) as source, (root/member.name).open('wb') as dest:
   import shutil
   shutil.copyfileobj(source,dest)
print('RECIPE_RECEIVED')
'''
    opts = ['-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','UpdateHostKeys=no','-o','ForwardAgent=no','-o','ConnectTimeout=8']
    ssh = shutil.which('ssh.exe') or shutil.which('ssh')
    base = [ssh,'-i','C:/Users/c00838614/.ssh/codex_tilexr_ep_demo_ed25519','-p','8120',*opts,'root@7.221.134.132']
    import shlex
    with bundle.open('rb') as stream:
        result = sp.run([*base,'python3 -c '+shlex.quote(extract)],stdin=stream,capture_output=True,timeout=120)
    assert result.returncode == 0, 'BASTION_RECIPE_TRANSFER_FAILED'
    command = 'python3 -c '+shlex.quote(extract)+' && python3 /home/cyj/combine32-compare/recipe/node_build.py'
    remote = 'import concurrent.futures as cf,json,pathlib,subprocess as sp\nopts='+repr(opts)+'\ncommand='+repr(command)+'\n'
    remote += '''def one(n):
 root=pathlib.Path('/home/cyj/combine32-compare')
 log=root/('node'+str(n)+'-build.log')
 with (root/'recipe').joinpath('relay.tar').open('rb') as stream, log.open('wb') as output:
  try:
   r=sp.run(['ssh',*opts,'root@7.248.102.'+str(n),command],stdin=stream,stdout=output,stderr=sp.STDOUT,timeout=2100)
   code=r.returncode
  except sp.TimeoutExpired: code=124
 lines=log.read_text(errors='replace').splitlines()
 picked=[x for x in lines if x.startswith(('RECIPE_RECEIVED','TILEXR_BUILD_OK','{','TEMPORARY_MOUNTS','BUILD_PREPARATION_ERROR'))]
 return {'node':n,'exit_code':code,'summary':picked[-8:]}
with cf.ThreadPoolExecutor(max_workers=4) as pool: rows=list(pool.map(one,[65,66,67,68]))
print(json.dumps(rows))
raise SystemExit(0 if all(row['exit_code']==0 for row in rows) else 1)
'''
    # 跳板机保留同一份归档，分别在四个 SSH 会话中传输。
    with bundle.open('rb') as stream:
        result = sp.run([*base,'cat > /home/cyj/combine32-compare/recipe/relay.tar'],stdin=stream,capture_output=True,timeout=120)
    assert result.returncode == 0, 'BASTION_RELAY_FAILED'
    result = sp.run([*base,'python3 -c "import sys;exec(sys.stdin.read())"'],input=remote,capture_output=True,text=True,timeout=2130)
    (stage/'build-relay.log').write_text(result.stdout+'\n'+result.stderr,encoding='utf-8')
    try:
        rows = json.loads(result.stdout)
    except ValueError:
        print('BUILD_RELAY_FAILED',result.returncode)
        return 1
    for row in rows:
        print(json.dumps(row,separators=(',',':')))
    return result.returncode


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print('GREEN_BUILD_ERROR',type(error).__name__,str(error)[:150])
        sys.exit(1)
