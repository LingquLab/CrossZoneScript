import hashlib,json,pathlib,runpy,subprocess

def main():
 here=pathlib.Path(__file__).parent;bundle=(here/'resources/lueelu-roce-896f815.bundle').read_bytes()
 code=(here/'lueelu_roce_896_preflight.py').read_text()+'\nCANDIDATE_REV='+repr('896f815cf26f2ae9fca6b73208c93ee27e38c902')+'\nBUNDLE_BYTES='+repr(bundle)+'\nBUNDLE_SHA='+repr(hashlib.sha256(bundle).hexdigest())+'\n'+(here/'lueelu_roce_896_build_remote.py').read_text()
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
 pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 p=subprocess.run(pre+['root@90.90.93.79','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=4350)
 pathlib.Path('lueelu-roce-896f815-build.transport.log').write_text(p.stdout+p.stderr)
 if p.stdout:
  result=json.loads(p.stdout.splitlines()[-1]);print(json.dumps(result,separators=(',',':')));assert result['status']=='WHEEL_BUILT_INSTALLED_CPU_VERIFIED','Build stopped; inspect saved receipt, never replay'
 assert p.returncode==0,'Build transport failed; inspect receipt before any retry: '+p.stderr[-400:]
if __name__=='__main__':main()
