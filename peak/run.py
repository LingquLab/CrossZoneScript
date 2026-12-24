"""在作业专属测试目录运行受限时长的前台命令。"""
import argparse,json,shlex,hashlib
import os,subprocess,tempfile,pathlib,shutil
P=pathlib.Path
d=P.home()/'.ssh'
key=next(p for p in d.iterdir() if p.name.lower() in ('public_huabei3_fp8','public_huabei3_fp8.pem','public_huabei3_fp8.key','id_rsa_public_huabei3_fp8'))

ap=argparse.ArgumentParser()
ap.add_argument('--args-file',required=True)
a=json.loads(P(ap.parse_args().args_file).read_text(encoding='utf-8'))
files={'u_export.py': '"""核对候选、回收每条峰值的五轮设备计数及三路排空时间。"""\nfrom u_run import *\nimport hashlib\ndef read(tag):\n d=P(tag)\n stat=json.loads((d/\'passed\').read_text())\n assert stat[\'rc\']==[0,0] and stat[\'cleanup_confirmed\']==\'ok\' and not (d/\'interference\').exists()\n for key in [\'before\',\'after\']:\n  for i in [5,7]:assert f\'No running processes found in NPU {i}\' in (d/key).read_text()\n raw=(d/\'points\').read_bytes()\n rows=[json.loads(s) for s in raw.splitlines()]\n assert len(rows)==stat[\'count\']\n for i in [0,1]:\n  ls=(d/str(i)).read_text(errors=\'replace\').splitlines()\n  result=[json.loads(l) for l in ls if l.startswith(\'{"type":"result"\')]\n  assert len(result)==1 and result[0][\'cleanup\']==result[0][\'return\']==0 and result[0][\'success\']\n  assert [l for l in ls if l.startswith(\'V \')]==[f\'V {j+1} {r[7]}\' for j,r in enumerate(rows)]\n  if not i:assert sum(l.startswith(\'S \') for l in ls)==8*len(rows)\n order=json.loads((d/\'order\').read_text()) if (d/\'order\').exists() else [0,1,2]\n print(\'G\',tag,len(rows),round(stat[\'elapsed\'],3),hashlib.sha256(raw).hexdigest())\n for idx,(name,m,ch,s,b,js,w,n,ticks,ids,ends) in enumerate(rows,1):\n  assert tag==name and len(ticks)==len(ends)==len(ids)==5\n  plane=[j for j in order for k in range(js[j])]\n  assert n==((48 if s<=1024 else 144)<<20)//s//sum(w)*sum(w)*s\n  assert all(t==max(e) and len(e)==sum(js)==len(set(c))==len(c) for t,c,e in zip(ticks,ids,ends))\n  pe=[[max([v for v,p in zip(e,plane) if p==j],default=0) for j in range(3)] for e in ends]\n  yield (m,ch,s),n/statistics.median(ticks),[name,idx,m,ch,s,b,js,w,n,ticks,order,pe,ids]\ndef export(tags):\n best={};codes={}\n for tag in tags:\n  for key,bw,r in read(tag):\n   if key not in best or best[key][0]<bw:best[key]=(bw,r)\n for key,(bw,r) in sorted(best.items()):\n  ids=r.pop()\n  nums=[]\n  for arr in ids:\n   k=tuple(arr)\n   if k not in codes:\n    codes[k]=len(codes)\n    print(\'I\',codes[k],\',\'.join(map(str,k)))\n   nums.append(codes[k])\n  print(\'U\',json.dumps(r+[nums,round(bw,7)],separators=(\',\',\':\')))\n print(\'DONE\',len(tags),len(best))\nif __name__==\'__main__\':export(sys.argv[1:])\n'}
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
