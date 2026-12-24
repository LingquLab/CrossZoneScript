"""在作业专属测试目录运行受限时长的前台命令。"""
import argparse,json,shlex,hashlib
import os,subprocess,tempfile,pathlib,shutil
P=pathlib.Path
d=P.home()/'.ssh'
key=next(p for p in d.iterdir() if p.name.lower() in ('public_huabei3_fp8','public_huabei3_fp8.pem','public_huabei3_fp8.key','id_rsa_public_huabei3_fp8'))

ap=argparse.ArgumentParser()
ap.add_argument('--args-file',required=True)
a=json.loads(P(ap.parse_args().args_file).read_text(encoding='utf-8'))
files={'refine.py': '"""补测 ALL3 双 Die 拐点与单 Die 选侧，以及单平面小包负载配比。"""\nfrom grid import SIZES\ndef candidates():\n for b in SIZES:\n  def row(ch,m,a,z,lanes,f,c,w,k,p,j):\n   unit=b*2*p*w*(a+z)\n   t=(48 if b<=1024 else 144)<<20\n   total=(t+unit-1)//unit*unit\n   assert total<=(100000000 if b<=1024 else 256000000)\n   assert 20+5*w*p<=3072 and 2*w*p<=1536 and 2*p<=128\n   assert w%k==0 and k<=8\n   return \' \'.join(map(str,[ch+\'_\'+m,b,a,z,*lanes,f,c,w,k,p,j]))\n  if b<=2048:\n   for f,c,w,k in [(8,16,24,8),(10,14,24,8),(6,12,18,6),(6,10,16,8)]:\n    yield row(\'all3\',\'2die_mj\',1,1,[1,3],f,c,w,k,600//w,2)\n  elif b==3584:\n   for a,z in [(2,1),(7,4),(9,5),(11,6),(12,7)]:\n    for p in [23,25]:yield row(\'all3\',\'2die_mj\',a,z,[1,3],8,16,24,8,p,2)\n  else:\n   for w,k in [(24,8),(18,6)]:\n    for p in {4096:[20,23,25],8192:[12,17,24],16384:[5,9,13],32768:[3,5,7],65536:[2,3,4]}[b]:\n     yield row(\'all3\',\'2die_mj\',2,1,[1,3],w//3,2*w//3,w,k,p,2)\n  for j in [1,2]:\n   w,k,f,c=(24,8,8,8) if b<=2048 else (18,6,2,4)\n   ps=[25] if b<=2048 else [31] if b<8192 else [4,9] if b<=16384 else [2,4]\n   for p in ps:\n    for a,z in [(1,0),(0,1)]:\n     yield row(\'all3\',\'1die_mj\' if j==2 else \'1die_1j\',a,z,[3,3],f,c,w,k,p,j)\n  if b<=4096:\n   for ch,lane in [(\'fm1\',0),(\'clos2\',2),(\'clos6\',1)]:\n    near=int(lane!=1)\n    for a,z in [(1,1),(9,8),(8,7)] if b<=2048 else [(1,1)]:\n     if near:a,z=z,a\n     yield row(ch,\'2die_mj\',a,z,[lane,lane],0,0,24,8,25,2)\n    yield row(ch,\'1die_mj\',1-near,near,[lane,lane],0,0,24,8,25,2)\n    if b<=1024:\n     yield row(ch,\'1die_mj\',near,1-near,[lane,lane],0,0,24,8,25,2)\n     for a,z in [(3,2),(2,1),(1,2)] if ch==\'fm1\' else [(5,4)]:\n      if near:a,z=z,a\n      yield row(ch,\'2die_mj\',a,z,[lane,lane],0,0,16,8,36,2)\nif __name__==\'__main__\':\n print(*dict.fromkeys(candidates()),sep=\'\\n\')\n', 'export_best.py': '"""检查两端退出、空闲、实测 Jetty 拓扑和共同计时，输出最优配置的五轮数值。"""\nimport sys,math,json,statistics,hashlib\nfrom pathlib import Path as P\nfrom batch import load,summary\ntags=sys.argv[1:]\nbest=load(tags)\nassert len(best)==120\nfor name in tags:\n d=P(name)\n for phase in [\'before\',\'after\']:\n  for n in [5,7]:assert f\'No running processes found in NPU {n}\' in (d/phase).read_text()\n end=json.loads((d/\'passed\').read_text())\n for rank in (0,1):\n  log=(d/str(rank)).read_text().splitlines()\n  eps=[list(map(int,l.split()[1:])) for l in log if l.startswith(\'ENDPOINT \')]\n  assert len(eps)==12 and len({x[0] for x in eps})==12\n  assert all(near==int(lane not in [1,11,31,32]) and die==int(lane>=30) and depth==end[\'depth\'] for lane,near,die,depth in eps)\n  assert sum(\'"2p_pingpong_cleanup_confirmed","status":"ok"\' in l for l in log)==1\n  assert not any(\'cleanup error\' in l for l in log)\n lines=(d/\'results.jsonl\').read_text().splitlines()\n print(\'RUN\',name,end[\'count\'],round(end[\'elapsed\'],3),hashlib.sha256((d/\'cases\').read_bytes()).hexdigest())\n for l in lines:\n  r=json.loads(l);ts=r[\'ticks\']\n  assert r[\'samples\']==5 and r[\'verified\']==1 and len(ts)==5\n  assert all(t==max(u,v)>0 and (u>0)==bool(r[\'bytes0\']) and (v>0)==bool(r[\'bytes1\']) for hz,t,u,v in ts)\n  bw=[r[\'total_bytes\']*hz/t/1e9 for hz,t,u,v in ts]\n  assert abs(statistics.median(bw)-r[\'bw_median_gbps\'])<.00006\n  assert abs(min(bw)-r[\'bw_min_gbps\'])<.00006 and abs(max(bw)-r[\'bw_max_gbps\'])<.00006\nfor key in sorted(best):\n r,tag,idx,case=best[key]\n ts=r[\'ticks\'];hz=ts[1][0]\n assert all(abs(t[0]-hz)<0.1 for t in ts)\n print(\'P\',tag,idx,case,r[\'bytes0\'],r[\'bytes1\'],r[\'sq_depth\'],hz,*(str(u)+\',\'+str(v) for _,_,u,v in ts),r[\'bw_median_gbps\'])\nprint(\'COMPLETE\')\n'}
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
