"""Resume verified-empty preparation directory on older host Python."""
import pathlib,runpy,tarfile,io,hashlib,json,subprocess,shlex
HERE=pathlib.Path(__file__).resolve().parent

def main():
 module=runpy.run_path(str(HERE/'configure_newpair.py'),run_name='configuration_definition')
 remote=module['REMOTE'].replace("r.mkdir(exist_ok=False)","assert r.is_dir() and not any(r.iterdir()), 'Preparation root is no longer empty'").replace("t.extractall(r,filter='data')","t.extractall(r)")
 b=io.BytesIO()
 with tarfile.open(fileobj=b,mode='w:gz') as out:
  for name in ['baseline81-source-only.tar.gz','newpair-communication.tar.gz']:
   with tarfile.open(name,mode='r:gz') as incoming:
    for member in incoming.getmembers():
     assert member.isfile() and not pathlib.PurePosixPath(member.name).is_absolute() and '..' not in pathlib.PurePosixPath(member.name).parts
     out.addfile(member,incoming.extractfile(member))
 data=b.getvalue();sha=hashlib.sha256(data).hexdigest()
 shared=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829');m=runpy.run_path(str(shared/'productfa10-performance-driver.py'))
 code='SHA='+repr(sha)+'\nHOST='+repr('90.90.93.79')+'\n'+remote
 pre=list(m['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ServerAliveInterval=10']
 p=subprocess.run(pre+['root@90.90.93.79','python3 -c '+shlex.quote(code)],input=data,capture_output=True,timeout=2100)
 pathlib.Path('newpair-host79-resume.log').write_bytes(p.stdout+p.stderr)
 result=json.loads(p.stdout.decode().splitlines()[-1]) if p.returncode==0 else {'status':'REMOTE_FAILED','rc':p.returncode}
 pathlib.Path('newpair-host79-resume-result.json').write_text(json.dumps(result));brief={k:result.get(k) for k in ['status','host','root','sdk_revision','device_launch','phase','error','python','env_script','SHMEM_ROOT']};print(json.dumps(brief));assert result['status']=='SDK_CPU_READY'

if __name__=='__main__':main()
