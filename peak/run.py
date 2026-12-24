"""在作业专属测试目录运行受限时长的前台命令。"""
import argparse,json,shlex,hashlib
import os,subprocess,tempfile,pathlib,shutil
P=pathlib.Path
d=P.home()/'.ssh'
key=next(p for p in d.iterdir() if p.name.lower() in ('public_huabei3_fp8','public_huabei3_fp8.pem','public_huabei3_fp8.key','id_rsa_public_huabei3_fp8'))

ap=argparse.ArgumentParser()
ap.add_argument('--args-file',required=True)
a=json.loads(P(ap.parse_args().args_file).read_text(encoding='utf-8'))
files={'edge.py': '"""补查单 Die 在 8 KiB 的拐点，并拉长双 Die 大包窗口。"""\nfrom grid import make\nfrom refine import candidates\ndef edge():\n seen=set(make(0,128,\'all3\'))|set(candidates())\n for b in (2048,4096,8192,16384,32768,65536):\n  for j in [1,2]:\n   if b>16384:continue\n   for die in (0,1):\n    for p in {2048:[16,21,24],4096:[16,22],8192:[12,16,20,25,28,32],16384:[12,16]}[b]:\n     w,k,f,c=(24,8,8,8) if b==2048 else (18,6,2,4)\n     row=f"all3_1die_{\'1j\' if j==1 else \'mj\'} {b} {1-die} {die} 3 3 {f} {c} {w} {k} {p} {j}"\n     if row not in seen:yield row\n  if b<=2048:continue\n  for w,k in [(12,6),(18,6),(24,8)]:\n   cap=min(600//w,256000000//(6*b*w))\n   for p in (cap,cap-1,cap-2):\n    u=w*p*b*6\n    n=((144*1048576+u-1)//u)*u\n    if n>256000000 or p<=0:continue\n    row=f\'all3_2die_mj {b} 2 1 1 3 {w//3} {w*2//3} {w} {k} {p} 2\'\n    if row not in seen:yield row\nif __name__==\'__main__\':print(*edge(),sep=\'\\n\')\n'}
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
