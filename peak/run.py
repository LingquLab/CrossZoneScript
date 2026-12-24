"""在作业专属测试目录运行受限时长的前台命令。"""
import argparse,json,shlex,hashlib
import os,subprocess,tempfile,pathlib,shutil
P=pathlib.Path
d=P.home()/'.ssh'
key=next(p for p in d.iterdir() if p.name.lower() in ('public_huabei3_fp8','public_huabei3_fp8.pem','public_huabei3_fp8.key','id_rsa_public_huabei3_fp8'))

ap=argparse.ArgumentParser()
ap.add_argument('--args-file',required=True)
a=json.loads(P(ap.parse_args().args_file).read_text(encoding='utf-8'))
files={'u_mix.py': '"""按同包长实测能力和 Jetty 数分配三路载荷，使用完全相同的候选集比较两种路径。"""\nfrom u_run import *\ndef weights(js):\n out={}\n for b in sizes:\n  w=[[1,2,6]]\n  if b<=2048:\n   if b==256:w.extend([[1,2,4],js,[2,3,6]])\n   if b==512:w.extend([[1,2,4],js,[2,4,9]])\n   if b==1024:w.extend([[1,2,4],[2,4,9]])\n   if b==2048:w.extend([[1,2,5],[2,4,11]])\n  elif b in [3584,4096]:w.append([10,20,59])\n  elif b>=8192:w.append([10,20,59])\n  out[b]=[]\n  for row in w:\n   a=[x//math.gcd(*row) for x in row]\n   if a not in out[b]:out[b].append(a)\n return out\nif __name__==\'__main__\':\n ap=argparse.ArgumentParser(description=__doc__)\n ap.add_argument(\'prefix\')\n ap.add_argument(\'groups\',nargs=\'+\',help=\'每组三路的 AIV 数，以逗号分隔\')\n ap.add_argument(\'--batch\',type=int,nargs=\'+\',default=[32,64],help=\'门铃批量，默认 32 64\')\n ap.add_argument(\'--mode\',choices=[\'scalar\',\'simt\',\'both\'],default=\'both\',help=\'默认两种实现均运行\')\n z=ap.parse_args();tags=[]\n with open(\'/tmp/tilexr-peak-5-7.lock\',\'a\') as lock:\n  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)\n  for g in z.groups:\n   js=list(map(int,g.split(\',\')))\n   for mode in [\'scalar\',\'simt\'] if z.mode==\'both\' else [z.mode]:\n    tag=z.prefix+(\'m\' if mode==\'scalar\' else \'s\')+\'x\'.join(map(str,js))\n    run(tag,mode,js,z.batch,weights(js) if min(js)>0 else None);tags.append(tag)\n summary(tags)\n'}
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
