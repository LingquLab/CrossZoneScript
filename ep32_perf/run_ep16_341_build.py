import pathlib,subprocess,hashlib,runpy,json,shlex
REV='341e617c46f8d19836f71510d49685749d02a3e3'
def main():
 w=pathlib.Path('ep16-341-source');w.mkdir();repo=w/'repo.git'
 def git(args):
  p=subprocess.run(['git',*map(str,args)],capture_output=True,timeout=240)
  with (w/'git.log').open('ab') as f:f.write(p.stdout+p.stderr)
  assert p.returncode==0,'Candidate Git preparation failed'
  return p.stdout.decode().strip()
 git(['init','--bare',repo]);git(['--git-dir',repo,'fetch','https://github.com/qizhiliu0639/DeepEP.git','refs/heads/personal/l00826879-ubx-o1-o3-ep16']);assert git(['--git-dir',repo,'rev-parse',REV])==REV;git(['--git-dir',repo,'update-ref','refs/heads/candidate',REV]);b=w/'candidate.bundle';git(['--git-dir',repo,'bundle','create',b.resolve(),'refs/heads/candidate']);data=b.read_bytes()
 code='BUNDLE_SHA='+repr(hashlib.sha256(data).hexdigest())+'\n'+pathlib.Path(__file__).with_name('ep16_341_build_remote.py').read_text()
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');pre=list(h['PRE'])+['-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 p=subprocess.run(pre+['root@90.90.93.81','/usr/bin/python3 -c '+shlex.quote(code)],input=data,capture_output=True,timeout=2900);pathlib.Path('ep16-341-build.transport.log').write_bytes(p.stdout+p.stderr)
 if p.stdout:
  obj=json.loads(p.stdout.decode().splitlines()[-1]);print(json.dumps(obj,separators=(',',':')))
 assert p.returncode==0,'Build stopped; read saved receipt before retry: '+p.stderr.decode(errors='replace')[-500:]
if __name__=='__main__':main()
