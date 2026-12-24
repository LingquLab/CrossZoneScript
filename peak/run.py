"""在作业专属测试目录运行受限时长的前台命令。"""
import argparse,json,shlex,hashlib
import os,subprocess,tempfile,pathlib,shutil
P=pathlib.Path
d=P.home()/'.ssh'
key=next(p for p in d.iterdir() if p.name.lower() in ('public_huabei3_fp8','public_huabei3_fp8.pem','public_huabei3_fp8.key','id_rsa_public_huabei3_fp8'))

ap=argparse.ArgumentParser()
ap.add_argument('--args-file',required=True)
a=json.loads(P(ap.parse_args().args_file).read_text(encoding='utf-8'))
files={'xck_export.py': '"""对各个核的整个发送循环累计时间做统计，分开计入 CKE 等待和 XN 发布。"""\nfrom pathlib import Path as P\nimport json,statistics as st,sys,hashlib\ndef read(name):\n d=P(name);assert (d/\'checked\').exists() and not P(name+\'.busy\').exists()\n a=json.loads((d/\'passed\').read_text())\n assert a[\'rc\']==[0,0] and a[\'cleanup_confirmed\']==\'ok\'\n for k in [\'before\',\'after\']:\n  for i in [5,7]:assert f\'No running processes found in NPU {i}\' in (d/k).read_text()\n for k in [\'0\',\'1\']:\n  log=(d/k).read_text(errors=\'ignore\')\n  assert log.count(\'"2p_pingpong_cleanup_confirmed","status":"ok"\')==1 and \'cleanup error\' not in log\n lines=(d/\'0\').read_text().splitlines()\n rows=[json.loads(l) for l in (d/\'results.jsonl\').read_text().splitlines()]\n assert a[\'count\']==len(rows)\n trace=[[list(map(int,x.split(\':\'))) for x in l.split()[1:]] for l in lines if l.startswith(\'XN \')]\n assert len(trace)==5*len(rows) or (name.startswith(\'xo\') and not trace)\n print(\'B\',name,len(rows),round(a[\'elapsed\'],2),hashlib.sha256((d/\'0\').read_bytes()).hexdigest())\n for i,r in enumerate(rows):\n  m=r[\'case\'];k=r[\'num_aivs_per_die\'];s=r[\'block_bytes\']\n  assert r[\'verified\']==1 and r[\'samples\']==len(r[\'ticks\'])==5 and r[\'hw_loops_per_die\']==24 and r[\'blocks_per_loop_bank\']==20\n  hz=r[\'ticks\'][1][0]\n  t=[[a,b] for h,v,a,b in r[\'ticks\'] if max(a,b)==v and abs(h-hz)<1]\n  assert len(t)==5\n  row=[name,i+1,m,s,k,r[\'bytes0\'],r[\'bytes1\'],hz,t,[],r[\'bw_median_gbps\']]\n  if trace:\n   u=trace[i*5:i*5+5]\n   assert all(len(z)==2*k==len({x[3] for x in z}) for z in u)\n   for die in [0,1]:\n    g=[z[die*k:die*k+k] for z in u]\n    expect=row[5+die]//(s*480)*({\'full\':480//k+1,\'shadow\':480//k+1,\'fold\':1,\'fill2\':480//k+1}.get(m,0))\n    assert all(x[2]==expect for z in g for x in z)\n    # 每个核分别求 5 轮的发布/回收占比，不跨核相加\n    D=[]\n    for j in range(k):\n     v=[z[j] for z in g]\n     D.append([round(st.median(100*x[col]/t[l][die] for l,x in enumerate(v)),2) for col in [0,1]])\n    cores=[tuple(x[3] for x in z) for z in g]\n    row[9].append([expect,len(set(cores)),min(cores[0]),max(cores[0]),D])\n  print(\'X\',json.dumps(row,separators=(\',\',\':\')))\n print(\'END\',name)\nif __name__==\'__main__\':\n for n in sys.argv[1:]:read(n)\n'}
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
