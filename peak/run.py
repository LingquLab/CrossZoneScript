"""在作业专属测试目录运行受限时长的前台命令。"""
import argparse,json,shlex,hashlib
import os,subprocess,tempfile,pathlib,shutil
P=pathlib.Path
d=P.home()/'.ssh'
key=next(p for p in d.iterdir() if p.name.lower() in ('public_huabei3_fp8','public_huabei3_fp8.pem','public_huabei3_fp8.key','id_rsa_public_huabei3_fp8'))

ap=argparse.ArgumentParser()
ap.add_argument('--args-file',required=True)
a=json.loads(P(ap.parse_args().args_file).read_text(encoding='utf-8'))
files={'u_focus.py': '"""补测更多单平面核数，按已测分平面吞吐修正小包的分流比例。"""\nfrom u_guard import *\ndef ratios():\n return {256:[[1,2,2],[3,6,7],[2,4,5],[4,7,9],[2,3,6],[1,2,3]],512:[[1,2,2],[3,6,7],[2,4,5],[4,7,9],[2,3,6],[1,2,3]],1024:[[1,2,3],[2,4,7],[3,6,10],[4,8,13],[1,2,4]],2048:[[1,2,6],[10,20,59],[10,20,58],[10,20,57]],3584:[[1,2,6],[10,20,59],[10,20,58]],4096:[[1,2,6],[10,20,59],[10,20,58]]}\nif __name__==\'__main__\':\n ap=argparse.ArgumentParser(description=__doc__)\n ap.add_argument("prefix",help="本次独立前缀")\n a=ap.parse_args();tags=[]\n with open(\'/tmp/tilexr-peak-5-7.lock\',\'a\') as lock:\n  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)\n  quiet()\n  for js,order in [([4,8,16],[0,1,2]),([4,8,16],[2,0,1]),([0,0,32],[0,1,2]),([0,16,0],[0,1,2])]:\n   for mode in [\'scalar\',\'simt\']:\n    tag=a.prefix+mode[1]+str(order[0])+\'z\'+\'x\'.join(map(str,js))\n    if not (P(tag)/\'passed\').exists():\n     print(\'start\',tag,time.ctime(),flush=True)\n     if min(js):run(tag,mode,js,[32,64],ratios(),sizes[:6],order=order)\n     else:run(tag,mode,js,[16,32,64])\n    tags.append(tag)\n  summary(tags)\n'}
remote="""set -eo pipefail
[[ "$MA_JOB_NAME" == *b9db057a-c06e-4853-860e-08173a9db68c* && "$(hostname)" == hyperinstance-ktx68-00003 ]] || exit 8
echo __PEAKCHECK__
cd /home/c00996840/ai/TileXR/b9db057a/peak-2f48
"""
if a.get('stage'):
 for f,s in files.items():
  assert f.replace('.','').replace('_','').isalnum()
  assert '\nEOF_PEAK\n' not in s
  if not s.endswith('\n'):s+='\n'
  remote+='cat > '+f+" <<'EOF_PEAK'\n"+s+'EOF_PEAK\necho "'+hashlib.sha256(s.encode()).hexdigest()+'  '+f+'" | sha256sum -c -\n'
remote+=a['cmd']+'\necho CHECK_DONE\n'
with tempfile.TemporaryDirectory() as t:
 k=P(t)/'known'
 if (d/'known_hosts').exists():shutil.copyfile(d/'known_hosts',k)
 p=subprocess.run([str(P(os.environ['SystemRoot'])/'System32/OpenSSH/ssh.exe'),'-T','-i',str(key),'-oIdentitiesOnly=yes','-oBatchMode=yes','-oConnectTimeout=10','-oStrictHostKeyChecking=accept-new','-oUserKnownHostsFile='+k.as_posix(),'-p','31586','root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com','bash -s'],input=remote.encode(),capture_output=True,timeout=a['limit'])
 out=p.stdout.decode(errors='replace').replace(chr(13),'').split('__PEAKCHECK__')[-1]
 print(''.join(c for c in out if c.isprintable() or c in '\n\t')[-60500:])
 print('rc',p.returncode)
 assert p.returncode==0 and 'CHECK_DONE' in out
