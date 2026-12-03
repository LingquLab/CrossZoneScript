"""Deploy the required-symbol loader correction and test both URMA groups under idle checks."""
import hashlib,json,pathlib,subprocess
from common import emit,scp
revision='7081ebe3e853bec32fccf37e9beb7fb49ef38282'
root=pathlib.Path(r'D:\7_server_check\crose-zone\TileXR-UBX-d54f5ef206e8')
work=pathlib.Path.cwd()/'ep16-urma-perf-rootfix';work.mkdir()
base='/root/cross-zone/f64d4494-df67-4390-94f1-cee9a1436f69/tilexr-ep16-batch-'+revision[:12]
mirror=root/'tilexr.git'
def local(argv,label):
 r=subprocess.run([str(v) for v in argv],capture_output=True,timeout=240)
 (work/(label+'.stdout')).write_bytes(r.stdout);(work/(label+'.stderr')).write_bytes(r.stderr)
 assert r.returncode==0,label+' failed'
local(['git','-C',mirror,'fetch','--no-recurse-submodules','https://github.com/SilentEmotion/TileXR.git',
 'refs/heads/test/ep16-first-hop-bandwidth'],'fetch')
local(['git','-C',mirror,'archive','--format=tar','--output='+str(work/'source.tar'),revision],'archive')
archives=[]
for name,p in [('source',work/'source.tar'),('spdlog',root/'spdlog.tar'),('picojson',root/'picojson.tar')]:
 archives.append({'name':name,'file':p.name,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()})
assert archives[1]['sha256']=='aef772155ac0db924898f1e567f347fe7b501adbd60e4ebcc7739612dc80d060'
assert archives[2]['sha256']=='87e7cf4564f8d0b4e1e92db33352c3b458d3f3dc442ecfb69bfa4bf2f80044ca'
(work/'inputs.json').write_text(json.dumps({'revision':revision,'archives':archives}),encoding='utf-8')
def remote(script,label,timeout):
 command=['cmd.exe','/d','/c',str(root/'tssh/tssh.cmd'),'-C','ep16compile','-c',
  'ep16-recompile-93ae1be5cb0f/clusters.json','-I','--timeout',str(timeout),'--','bash','-s']
 r=subprocess.run(command,input=script.encode(),capture_output=True,timeout=timeout+30)
 (work/(label+'.stdout')).write_bytes(r.stdout);(work/(label+'.stderr')).write_bytes(r.stderr)
 emit({'stage':label,'exit_code':r.returncode,'output':r.stdout.decode(errors='replace')[-25000:]})
 assert r.returncode==0,label+' failed; inspect saved effects without replay'
remote('set -eu\nmkdir '+base+'\n','mkdir',30)
entries=['tilexr_ep16_compile_remote.py','ep16_urma_perf_rootfix_remote.py','ep16_urma_perf_rootfix_run_remote.py','ep16_rootinfo_probe.cpp','ep16_init_probe.cpp']
for p in [work/'source.tar',root/'spdlog.tar',root/'picojson.tar',work/'inputs.json',*[pathlib.Path(__file__).with_name(v) for v in entries]]:
 scp('90.90.93.86',p,base+'/'+p.name,'ep16-fixed-upload-'+p.name)
remote('set -eu\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null 2>&1\n'+
 '/usr/bin/python3 '+base+'/tilexr_ep16_compile_remote.py '+base+'\n'+
 'exec /usr/bin/python3 '+base+'/ep16_urma_perf_rootfix_remote.py '+base+'\n','build-test',2000)
