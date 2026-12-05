import pathlib,runpy,subprocess,json,hashlib

def main():
 here=pathlib.Path(__file__).parent;data=(here/'resources/ep16-3bcc-p0-1038dbb.bundle').read_bytes();prefix=''.join(k+'='+repr(v)+chr(10) for k,v in {'CANDIDATE_REV':'1038dbb4fdd16412d4bfa51ea93fa0e81d55ed21','BUNDLE_BYTES':data,'BUNDLE_SHA':hashlib.sha256(data).hexdigest()}.items())
 code=prefix+(here/'ep16_79_3bcc_p0_build_remote.py').read_text();h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10'];p=subprocess.run(pre+['root@90.90.93.79','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=2500);pathlib.Path('ep16-79-3bcc-p0-1038dbb-build.transport.log').write_text(p.stdout+p.stderr)
 if p.stdout:
  result=json.loads(p.stdout.splitlines()[-1]);print(json.dumps(result,separators=(',',':')));assert result.get('status')=='WHEEL_BUILT_INSTALLED_CPU_VERIFIED','P0 build did not pass; preserve receipt'
 assert p.returncode==0,'P0 preparation failed; read saved receipt before retry: '+p.stderr[-500:]
if __name__=='__main__':main()
