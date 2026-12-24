"""在作业专属测试目录运行受限时长的前台命令。"""
import argparse,json,shlex,hashlib
import os,subprocess,tempfile,pathlib,shutil
P=pathlib.Path
d=P.home()/'.ssh'
key=next(p for p in d.iterdir() if p.name.lower() in ('public_huabei3_fp8','public_huabei3_fp8.pem','public_huabei3_fp8.key','id_rsa_public_huabei3_fp8'))

ap=argparse.ArgumentParser()
ap.add_argument('--args-file',required=True)
a=json.loads(P(ap.parse_args().args_file).read_text(encoding='utf-8'))
files={'grid.py': '"""生成按包长分配的单向独立测试批次，按每个平面实际参与的 Jetty 计数。"""\nimport argparse,math\nfrom pathlib import Path\nSIZES=[256,512,1024,2048,3584,4096,8192,16384,32768,65536]\ndef make(c6die,depth,group):\n for size in SIZES:\n  for ch,lane in [(\'fm1\',0),(\'clos2\',2),(\'clos6\',1),(\'all3\',3)]:\n   if group!=\'all\' and group!=ch:continue\n   near=c6die if lane==1 else 1-c6die\n   for mode,j in [(\'2die_mj\',2),(\'1die_mj\',2),(\'1die_1j\',1)]:\n    dual=mode==\'2die_mj\'\n    plans=[]\n    if lane!=3:\n     for w in ([16,24] if depth==64 else [24,16]):\n      plans.append((w,8,0,0,1,int(dual)))\n      if dual and size<=2048:plans.append((w,8,0,0,9,8))\n    elif not dual:\n     if size<=2048:plans.append((24,8,8,8,1,0))\n     else:plans.extend([(18,6,2,4,1,0),(9,3,1,2,1,0)] if j==1 else [(18,6,2,4,1,0)])\n    elif size<=2048:\n     plans.extend([(24,8,8,16,1,1),(16,8,6,10,1,1),(20,5,8,12,1,1)])\n     if size<2048:plans.append((16,8,8,8,1,1))\n    else:\n     plans.extend([(24,8,8,16,1,2),(18,6,6,12,1,2)])\n     if size==3584:plans.extend([(24,8,8,16,4,7),(24,8,8,16,5,9)])\n    for W,K,f,c,a,b in plans:\n     lanes=[lane,lane];weights=[0,0]\n     weights[near],weights[1-near]=a,b\n     if dual and lane==3:lanes[c6die]=1\n     pmax=min(1536//(2*W),512//W,depth//2,max(2,12582912//(W*size)))\n     for p in sorted(set([pmax,max(2,pmax//2)] if depth==64 else [min(pmax,16 if size<=4096 else 6)])):\n      unit=2*W*p*size*sum(weights)\n      t=(48 if size<=1024 else 144)<<20\n      total=((t+unit-1)//unit)*unit\n      if total>(100000000 if size<=1024 else 256000000):continue\n      assert W%K==0 and W<=24 and 2*W*p<=1536 and 6*4*depth<=4096\n      yield \' \'.join(map(str,[ch+\'_\'+mode,size,*weights,*lanes,f,c,W,K,p,j]))\nif __name__==\'__main__\':\n ap=argparse.ArgumentParser(description=__doc__)\n ap.add_argument(\'--c6-die\',type=int,required=True,choices=[0,1],help=\'实测 6 口端点 Die，必填\')\n ap.add_argument(\'--depth\',type=int,default=64,choices=[64,128],help=\'SQ 深度，默认 64\')\n ap.add_argument(\'--group\',choices=[\'fm1\',\'clos2\',\'clos6\',\'all3\',\'all\'],default=\'all\',help=\'默认全部通道\')\n a=ap.parse_args()\n print(*make(a.c6_die,a.depth,a.group),sep=\'\\n\')\n', 'batch.py': '"""分组执行矩阵，按所有正式样本的中位数挑选配置。"""\nimport sys,json,argparse,subprocess as sp\nfrom pathlib import Path as P\nfrom grid import make,SIZES\ndef load(tags):\n best={};count=0\n for tag in tags:\n  d=P(tag);end=json.loads((d/\'passed\').read_text())\n  assert end[\'rc\']==[0,0] and end[\'cleanup_confirmed\']==\'ok\' and (d/\'after\').exists()\n  lines=(d/\'results.jsonl\').read_text().splitlines()\n  cases=(d/\'cases\').read_text().splitlines()\n  assert len(lines)==end[\'count\']==len(cases)\n  for idx,(line,case) in enumerate(zip(lines,cases)):\n   r=json.loads(line);assert r[\'verified\']==1 and r[\'topology\']==\'intra_node\' and r[\'num_banks\']==2\n   key=(r[\'case\'],r[\'block_bytes\'])\n   assert case.split()[:2]==[key[0],str(key[1])]\n   count+=1\n   if key not in best or best[key][0][\'bw_median_gbps\']<r[\'bw_median_gbps\']:best[key]=(r,tag,idx,case)\n print(\'TOTAL\',count,\'BEST\',len(best))\n return best\ndef summary(tags):\n best=load(tags)\n for c in sorted(set(k[0] for k in best)):\n  print(c,*[round(best[c,b][0][\'bw_median_gbps\'],2) if (c,b) in best else \'-\' for b in SIZES])\nif __name__==\'__main__\':\n ap=argparse.ArgumentParser(description=__doc__)\n ap.add_argument(\'prefix\');ap.add_argument(\'channels\',nargs=\'+\',choices=[\'all3\',\'fm1\',\'clos2\',\'clos6\'])\n ap.add_argument(\'--depths\',type=int,nargs=\'+\',choices=[64,128],default=[64,128],help=\'每 Jetty SQ 深度，默认 64 128\')\n args=ap.parse_args();tags=[]\n for ch in args.channels:\n  for depth in args.depths:\n   tag=args.prefix+ch+str(depth)\n   path=P(tag+\'.in\')\n   with path.open(\'x\') as f:print(*make(0,depth,ch),sep=\'\\n\',file=f)\n   sp.run([sys.executable,\'runner.py\',tag,str(path),\'--depth\',str(depth)],check=True,timeout=720)\n   tags.append(tag)\n summary(tags)\n'}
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
