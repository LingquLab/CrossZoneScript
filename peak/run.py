"""在作业专属测试目录运行受限时长的前台命令。"""
import argparse,json,shlex,hashlib
import os,subprocess,tempfile,pathlib,shutil
P=pathlib.Path
d=P.home()/'.ssh'
key=next(p for p in d.iterdir() if p.name.lower() in ('public_huabei3_fp8','public_huabei3_fp8.pem','public_huabei3_fp8.key','id_rsa_public_huabei3_fp8'))

ap=argparse.ArgumentParser()
ap.add_argument('--args-file',required=True)
a=json.loads(P(ap.parse_args().args_file).read_text(encoding='utf-8'))
files={'u_pair.py': '"""在两种实现的同配置交集中，按两者的平均中位带宽择优。"""\nfrom u_run import *\ndef paired(tags):\n groups={}\n for tag in tags:\n  d=P(tag)\n  assert (d/\'passed\').exists()\n  order=(d/\'order\').read_text() if (d/\'order\').exists() else \'[0, 1, 2]\'\n  for idx,line in enumerate((d/\'points\').read_text().splitlines(),1):\n   _,m,ch,s,b,js,w,n,t,ids,ends=json.loads(line)\n   key=ch,s,b,tuple(js),tuple(w),n,tuple(json.loads(order))\n   bank=groups.setdefault(key,{})\n   if m not in bank:bank[m]=(n/statistics.median(t),tag,idx,t)\n best={}\n for k,v in groups.items():\n  assert len(v)==2\n  mean=statistics.mean(x[0] for x in v.values())\n  if k[:2] not in best or mean>best[k[:2]][0]:best[k[:2]]=mean,k,v\n print(\'PAIRS\',len(groups))\n for k in sorted(best):\n  _,cfg,v=best[k]\n  print(\'C\',json.dumps([*cfg,*[v[m][1:] for m in [\'scalar\',\'simt\']]],separators=(\',\',\':\')))\nif __name__==\'__main__\':paired(sys.argv[1:])\n'}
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
