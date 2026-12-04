import pathlib,subprocess,hashlib,runpy,json,shlex,base64,uuid
REV='341e617c46f8d19836f71510d49685749d02a3e3'
def main():
 w=pathlib.Path('ep16-341-source-'+uuid.uuid4().hex[:12]);w.mkdir();repo=w/'repo.git'
 def git(args):
  p=subprocess.run(['git',*map(str,args)],capture_output=True,timeout=240)
  with (w/'git.log').open('ab') as f:f.write(p.stdout+p.stderr)
  assert p.returncode==0,'Candidate Git preparation failed'
  return p.stdout.decode().strip()
 cached=pathlib.Path('ep16-341-source/candidate.bundle').resolve();assert cached.is_file(),'Original pinned bundle not found; stop without fetching'
 refs=git(['bundle','list-heads',cached]);assert any(line.split()==[REV,'refs/heads/candidate'] for line in refs.splitlines()),'Bundle revision mismatch'
 git(['init','--bare',repo]);git(['--git-dir',repo,'fetch',cached,'refs/heads/candidate']);assert git(['--git-dir',repo,'rev-parse','FETCH_HEAD'])==REV
 data=cached.read_bytes();(w/'bundle-provenance.json').write_text(json.dumps({'path':str(cached),'revision':REV,'sha256':hashlib.sha256(data).hexdigest(),'network_fetch':False}))
 code='import base64\nBUNDLE_BYTES=base64.b64decode('+repr(base64.b64encode(data).decode())+')\nBUNDLE_SHA='+repr(hashlib.sha256(data).hexdigest())+'\n'+pathlib.Path(__file__).with_name('ep16_341_build_remote.py').read_text()
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');pre=list(h['PRE'])+['-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 check="import pathlib,json;p=pathlib.Path('/root/deepep-build-validation/ep16-341e617c46f8-v1');print(json.dumps({'receipt_exists':(p/'build-result.json').exists(),'source_exists':(p/'source').exists()}))"
 q=subprocess.run(pre+['root@90.90.93.81','/usr/bin/python3 -'],input=check,capture_output=True,text=True,timeout=30);assert q.returncode==0
 state=json.loads(q.stdout);pathlib.Path('pre-build-recovery-state.json').write_text(json.dumps(state));assert not state['receipt_exists'] and not state['source_exists'],'Existing build state: inspect without replay'
 p=subprocess.run(pre+['root@90.90.93.81','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=2900);pathlib.Path('ep16-341-build.transport.log').write_text(p.stdout+p.stderr)
 if p.stdout:
  obj=json.loads(p.stdout.splitlines()[-1]);print(json.dumps(obj,separators=(',',':')))
 assert p.returncode==0,'Build stopped; read saved receipt before retry: '+p.stderr[-500:]
if __name__=='__main__':main()
