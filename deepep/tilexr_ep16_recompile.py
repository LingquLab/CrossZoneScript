"""Transfer only corrected source and compile it; retain the completed runtime build."""
import hashlib
import json
import pathlib
import subprocess
from common import scp,emit
revision='93ae1be5cb0f2f1d4140ba284be17e16f3b7fa2b'
root=pathlib.Path(r'D:\7_server_check\crose-zone\TileXR-UBX-d54f5ef206e8')
work=pathlib.Path.cwd()/('ep16-recompile-'+revision[:12])
work.mkdir()
base='/root/cross-zone/f64d4494-df67-4390-94f1-cee9a1436f69/tilexr-ep16-batch-'+revision[:12]
mirror=root/'tilexr.git'
def local(argv,label):
    r=subprocess.run([str(x) for x in argv],capture_output=True,timeout=180)
    (work/(label+'.stdout')).write_bytes(r.stdout)
    (work/(label+'.stderr')).write_bytes(r.stderr)
    assert r.returncode==0,label+' failed'
local(['git','-C',mirror,'fetch','--no-recurse-submodules','https://github.com/SilentEmotion/TileXR.git',
       'refs/heads/test/ep16-first-hop-bandwidth'],'fetch')
local(['git','-C',mirror,'archive','--format=tar','--output='+str(work/'source.tar'),revision],'archive')
manifest={'revision':revision,'source_sha256':hashlib.sha256((work/'source.tar').read_bytes()).hexdigest(),
    'runtime_revision':'38c4d3f90b540c0b579b2acd64168a841c811fcc',
    'runtime_install':'/root/cross-zone/f64d4494-df67-4390-94f1-cee9a1436f69/tilexr-ep16-batch-38c4d3f90b54/runtime-install'}
(work/'inputs.json').write_text(json.dumps(manifest),encoding='utf-8')
(work/'clusters.json').write_text(json.dumps({'version':1,'clusters':{'ep16compile':{'user':'root',
    'hosts':[{'name':'node86','address':'90.90.93.86'}]}}}),encoding='utf-8')
def remote(script,label,timeout):
    command=['cmd.exe','/d','/c',str(root/'tssh/tssh.cmd'),'-C','ep16compile','-c',str(work/'clusters.json'),
             '-I','--timeout',str(timeout),'--','bash','-s']
    r=subprocess.run(command,input=script.encode(),capture_output=True,timeout=timeout+30)
    (work/(label+'.stdout')).write_bytes(r.stdout)
    (work/(label+'.stderr')).write_bytes(r.stderr)
    emit({'stage':label,'exit_code':r.returncode,'output':r.stdout.decode(errors='replace')[-12000:]})
    assert r.returncode==0,label+' failed; inspect saved logs'
remote('set -eu\nmkdir '+base+'\n','mkdir',30)
for path in [work/'source.tar',work/'inputs.json',pathlib.Path(__file__).with_name('tilexr_ep16_recompile_remote.py')]:
    scp('90.90.93.86',path,base+'/'+path.name,'ep16-recompile-upload-'+path.name)
remote('set -eu\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null 2>&1\n'+
       'exec /usr/bin/python3 '+base+'/tilexr_ep16_recompile_remote.py '+base+'\n','compile',1200)
