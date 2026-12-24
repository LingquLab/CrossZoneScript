"""在作业专属测试目录运行受限时长的前台命令。"""
import argparse,json,shlex,hashlib
import os,subprocess,tempfile,pathlib,shutil
P=pathlib.Path
d=P.home()/'.ssh'
key=next(p for p in d.iterdir() if p.name.lower() in ('public_huabei3_fp8','public_huabei3_fp8.pem','public_huabei3_fp8.key','id_rsa_public_huabei3_fp8'))

ap=argparse.ArgumentParser()
ap.add_argument('--args-file',required=True)
a=json.loads(P(ap.parse_args().args_file).read_text(encoding='utf-8'))
files={'xck_pack.py': '"""按组读取通过核验的批次，保留可复算的窗口、发布与等待时间及来源。"""\nimport io,contextlib\nfrom xck_export import *\ndef export(group):\n buf=io.StringIO()\n with contextlib.redirect_stdout(buf): read(group)\n cur=[]\n for l in buf.getvalue().splitlines():\n  if not l.startswith(\'X \'):\n   if l.startswith(\'B \'):print(l)\n   continue\n  tag,i,m,s,k,n0,n1,hz,t,die,bw=json.loads(l[2:])\n  assert round(abs(st.median((n0+n1)*hz/max(u,v)/1e9 for u,v in t)-bw),6)<0.0001\n  if i==1:print(\'H\',tag,hz)\n  def stats(d):\n   w,n,lo,hi,data=d\n   v=[round(st.median([a[i] for a in data]),2) for i in [0,1]]\n   return [w,*v,min(a[0] for a in data),max(a[0] for a in data)]\n  z=[stats(d) for d in die]\n  print(\'D\',tag,i,m,s,k,n0,n1,*(f\'{x},{y}\' for x,y in t),*(\',\'.join(map(str,o)) for o in z))\n  if s==256 and k==8 and tag.startswith(\'xa\'):print(\'A\',tag,i,json.dumps(die,separators=(\',\',\':\')))\n print(\'DONE\',group)\nif __name__==\'__main__\':\n for group in sys.argv[1:]:export(group)\n'}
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
