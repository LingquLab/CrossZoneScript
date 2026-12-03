"""Fetch one immutable TileXR candidate, transfer it to .86, and compile only."""
import hashlib
import json
import pathlib
import re
import subprocess
import sys
from common import emit, scp

args = json.loads(sys.argv[1]) if len(sys.argv) > 1 else {}
revision = args['revision']
assert re.fullmatch('[0-9a-f]{40}', revision)
root = pathlib.Path(r'D:\7_server_check\crose-zone\TileXR-UBX-d54f5ef206e8')
work = pathlib.Path.cwd() / 'ep16-compile'
work.mkdir()
base = '/root/cross-zone/f64d4494-df67-4390-94f1-cee9a1436f69/tilexr-ep16-batch-' + revision[:12]
manifest = {'revision': revision, 'archives': []}
mirror = root / 'tilexr.git'

def local(argv, name, timeout=180):
    result = subprocess.run([str(x) for x in argv], capture_output=True, timeout=timeout)
    (work/(name+'.stdout')).write_bytes(result.stdout)
    (work/(name+'.stderr')).write_bytes(result.stderr)
    assert result.returncode == 0, name + ' failed; inspect saved logs'

local(['git', '-C', mirror, 'fetch', '--no-recurse-submodules', 'https://github.com/SilentEmotion/TileXR.git',
       'refs/heads/test/ep16-first-hop-bandwidth'], 'fetch')
local(['git', '-C', mirror, 'cat-file', '-e', revision+'^{commit}'], 'verify-revision')
source = work/'source.tar'
local(['git', '-C', mirror, 'archive', '--format=tar', '--output='+str(source), revision], 'archive')
for name, archive in [('source', source), ('spdlog', root/'spdlog.tar'), ('picojson', root/'picojson.tar')]:
    manifest['archives'].append({'name': name, 'file': archive.name,
                                'sha256': hashlib.sha256(archive.read_bytes()).hexdigest()})
assert manifest['archives'][1]['sha256']=='aef772155ac0db924898f1e567f347fe7b501adbd60e4ebcc7739612dc80d060'
assert manifest['archives'][2]['sha256']=='87e7cf4564f8d0b4e1e92db33352c3b458d3f3dc442ecfb69bfa4bf2f80044ca'
(work/'inputs.json').write_text(json.dumps(manifest), encoding='utf-8')
(work/'clusters.json').write_text(json.dumps({'version':1,'clusters':{'ep16compile':{'user':'root',
    'hosts':[{'name':'node86','address':'90.90.93.86'}]}}}), encoding='utf-8')

def remote(script, label, timeout):
    command = ['cmd.exe','/d','/c',str(root/'tssh/tssh.cmd'),'-C','ep16compile','-c',str(work/'clusters.json'),
               '-I','--timeout',str(timeout),'--','bash','-s']
    result = subprocess.run(command, input=script.encode(), capture_output=True, timeout=timeout+30)
    (work/(label+'.stdout')).write_bytes(result.stdout)
    (work/(label+'.stderr')).write_bytes(result.stderr)
    emit({'stage':label,'exit_code':result.returncode,'output':result.stdout.decode(errors='replace')[-22000:]})
    assert result.returncode==0, label+' failed; inspect saved logs'

remote('set -eu\nmkdir '+base+'\n', 'mkdir', 30)
for archive in [source,root/'spdlog.tar',root/'picojson.tar',work/'inputs.json',
                pathlib.Path(__file__).with_name('tilexr_ep16_compile_remote.py')]:
    scp('90.90.93.86', archive, base+'/'+archive.name, 'ep16-upload-'+archive.name)
remote('set -eu\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null 2>&1\n'+
       'exec /usr/bin/python3 '+base+'/tilexr_ep16_compile_remote.py '+base+'\n', 'compile', 1350)
