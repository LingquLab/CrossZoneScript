"""更新独立安装的 Controller 参数校验，核对固定提交差异和既有 Kernel/Worker 身份。"""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile


parser = argparse.ArgumentParser()
parser.add_argument('--args-file', required=True, type=Path)
args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
revision = args['revision']
base = 'aeb4d2fafc82712d81501356beec8186f286b083'
assert re.fullmatch('[a-f0-9]{40}', revision)
key = Path(args['key'])
assert key.is_file()
os.environ.update(GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='never', MSYS2_ARG_CONV_EXCL='*')
workspace = Path(tempfile.mkdtemp(prefix='profile-cli-', dir=Path.cwd())).resolve()
source = workspace / 'source'
ssh = [shutil.which('ssh'), '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=no',
       '-o', 'ConnectTimeout=12', '-i', str(key), '-p', str(args['port']), args['user'] + '@' + args['host']]
with (workspace / 'update.log').open('wb') as log:
    def run(command, timeout=40, **kwargs):
        return subprocess.check_output(command, stderr=log, timeout=timeout, **kwargs)
    run(['git', 'init', '--quiet', str(source)])
    run(['git', '-C', str(source), 'remote', 'add', 'origin', 'https://github.com/LingquLab/TileXR.git'])
    run(['git', '-C', str(source), 'fetch', '--quiet', '--no-tags', 'origin', base, revision], 180)
    changed = run(['git', '-C', str(source), 'diff', '--name-only', base, revision]).decode().splitlines()
    assert changed == ['tools/unitest/controller/__main__.py']
    content = run(['git', '-C', str(source), 'show', revision + ':tools/unitest/controller/__main__.py'])
    import hashlib
    digest = hashlib.sha256(content).hexdigest()
    staging = args['root'] + '/controller-main-' + revision + '.py'
    run([*ssh, 'test ! -e ' + shlex.quote(staging) + ' && cat > ' + shlex.quote(staging)], input=content)
    remote = r'''import hashlib,json,os,sys
from pathlib import Path
root=Path(sys.argv[1]);revision=sys.argv[2];expected=sys.argv[3]
manifest_path=root/'manifest.json'
manifest=json.loads(manifest_path.read_text())
install=Path(manifest['install'])
for artifact in manifest['artifacts'].values():
 assert hashlib.sha256(Path(artifact['path']).read_bytes()).hexdigest()==artifact['sha256']
for p in Path('/proc').iterdir():
 if not p.name.isdigit() or int(p.name)==os.getpid():continue
 try: argv=(p/'cmdline').read_bytes().decode(errors='replace').split('\0')
 except OSError:continue
 assert not any(a.startswith(str(install)+'/') or a==str(root/'profile_runner.py') for a in argv),'Task processes still active'
staging=root/('controller-main-'+revision+'.py')
assert hashlib.sha256(staging.read_bytes()).hexdigest()==expected
destination=install/'share/tilexr-unitest/controller/__main__.py'
assert destination.is_file()
previous=root/'controller-main-before-cli-fix.py'
assert not previous.exists()
previous.write_bytes(destination.read_bytes())
temporary=destination.with_suffix('.tmp')
temporary.write_bytes(staging.read_bytes())
temporary.replace(destination)
manifest['unitest_revision']=revision
manifest['artifacts']['controller_main']={'path':str(destination),'sha256':expected}
manifest_path.write_text(json.dumps(manifest,indent=2)+'\n')
print(json.dumps({'kernel_revision':manifest['revision'],'unitest_revision':revision,'controller_main_sha256':expected,'kernel_and_worker_unchanged':True,'npu_tests_started':False}))
'''
    output = run([*ssh, 'python3 -c ' + shlex.quote(remote) + ' ' +
                  shlex.join([args['root'], revision, digest])], 50)
print(json.dumps(json.loads(output.decode().splitlines()[-1])))
