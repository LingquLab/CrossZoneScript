"""在作业专属测试目录运行受限时长的前台命令。"""
import argparse,json,shlex,hashlib
import os,subprocess,tempfile,pathlib,shutil
P=pathlib.Path
d=P.home()/'.ssh'
key=next(p for p in d.iterdir() if p.name.lower() in ('public_huabei3_fp8','public_huabei3_fp8.pem','public_huabei3_fp8.key','id_rsa_public_huabei3_fp8'))

ap=argparse.ArgumentParser()
ap.add_argument('--args-file',required=True)
a=json.loads(P(ap.parse_args().args_file).read_text(encoding='utf-8'))
files={'xck_auto.py': '"""有界串行执行并报告明确的占用、清理、失败状态。"""\nfrom xck_runner import *\nimport xck_scan\ndef stable(seconds):\n t0=time.monotonic();since=None;last=-60\n while time.monotonic()-t0<seconds:\n  free=False\n  try:\n   idle()\n   free=True\n  except AssertionError:pass\n  now=time.monotonic()\n  if free:\n   if since is None:since=now\n   if now-since>=21:return\n  else:since=None\n  if now-t0-last>=40:\n   last=now-t0;print(\'observe\',time.ctime(),int(last),free,flush=True)\n  time.sleep(4 if free else 12)\n raise TimeoutError(\'occupied\')\ndef launch(tag,kind,seconds):\n print(\'plan\',tag,kind,time.ctime(),flush=True)\n with open(\'/tmp/tilexr-peak-5-7.lock\',\'a\') as lock:\n  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)\n  stable(seconds)\n  print(\'start\',tag,time.ctime(),flush=True)\n  import threading\n  stop=threading.Event()\n  def monitor():\n   while not stop.wait(2):\n    try:\n     a=sp.check_output([\'npu-smi\',\'info\'],timeout=12).decode()\n     for l in a.splitlines():\n      if xck_scan.re.search(r\'^\\|\\s*[57]\\s+\\d+\\s+\\S+\',l) and not xck_scan.re.search(r\'\\b(xck_links|links)\\b\',l):\n       with open(tag+\'.busy\',\'a\') as f:print(time.ctime(),l[:90],file=f)\n    except Exception as e:\n     with open(tag+\'.busy\',\'a\') as f:print(time.ctime(),type(e).__name__,file=f)\n  matrix=\'smoke\' if kind==\'small\' else tag+\'.in\'\n  rows=xck_scan.panel(kind)\n  content=\'\'.join(f\'{m} {s} {2 if s>=4096 else 1} 1 1 3 8 16 24 {k} 20 2\\n\' for m,s,k in rows)\n  if P(matrix).exists():assert P(matrix).read_text()==content\n  else:P(matrix).write_text(content)\n  t=threading.Thread(target=monitor);t.start()\n  try:\n   if kind==\'orig\':\n    import runner\n    runner.run(tag,matrix,128)\n   else:run(tag,matrix,128)\n  finally:stop.set();t.join()\n  assert not P(tag+\'.busy\').exists()\n  d=P(tag)\n  a=[json.loads(l) for l in (d/\'results.jsonl\').read_text().splitlines()]\n  assert len(a)==len(rows)\n  for r,(m,s,k) in zip(a,rows):\n   assert r[\'case\']==m and r[\'verified\']==1 and r[\'num_aivs_per_die\']==k and r[\'block_bytes\']==s\n   if s==256:print(m,s,k,r[\'total_mpps_median\'],r[\'bw_median_gbps\'])\n  (d/\'checked\').write_text(\'ok\')\n  print(\'done\',tag,time.ctime(),flush=True)\nif __name__==\'__main__\':\n ap=argparse.ArgumentParser(description=__doc__)\n ap.add_argument(\'specs\',nargs=\'+\',help=\'每个批次按标签,方案传入\')\n ap.add_argument(\'--wait\',type=int,default=900,help=\'首批空闲观察上限秒数，默认900，后续各180秒\')\n a=ap.parse_args()\n for i,s in enumerate(a.specs):\n  tag,kind=s.split(\',\')\n  assert tag.isalnum() and not P(tag).exists()\n  launch(tag,kind,180 if i else a.wait)\n'}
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
