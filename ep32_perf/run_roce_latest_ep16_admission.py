import pathlib,runpy,subprocess,json,base64,hashlib
def main():
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
 pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 data=(pathlib.Path(__file__).parent/'resources/roce-latest-ep16-admission-a68cb98.tar.gz').read_bytes();code='import base64\nARCHIVE=base64.b64decode('+repr(base64.b64encode(data).decode())+')\nARCHIVE_SHA='+repr(hashlib.sha256(data).hexdigest())+'\n'+pathlib.Path(__file__).with_name('roce_latest_ep16_admission_remote.py').read_text();p=subprocess.run(pre+['root@90.90.93.79','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=1650)
 pathlib.Path('roce-latest-ep16-admission.transport.log').write_text(p.stdout+p.stderr);assert p.returncode==0,'CPU admission verification failed: '+p.stderr[-1500:]
 obj=json.loads(p.stdout.splitlines()[-1]);pathlib.Path('roce-latest-ep16-admission-result.json').write_text(json.dumps(obj,indent=2));print(json.dumps(obj))
if __name__=='__main__':main()
