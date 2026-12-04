import pathlib,runpy,subprocess,json,base64,hashlib
def main():
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
 pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 data=pathlib.Path(__file__).with_name('resources').joinpath('ep16-baseline5abd-from341.bundle').read_bytes();base=pathlib.Path('ep16-341-source/candidate.bundle');assert base.is_file();prefix='import base64\nBASE_BUNDLE_BYTES=base64.b64decode('+repr(base64.b64encode(base.read_bytes()).decode())+')\nBUNDLE_BYTES=base64.b64decode('+repr(base64.b64encode(data).decode())+')\nBUNDLE_SHA='+repr(hashlib.sha256(data).hexdigest())+'\n';code=prefix+pathlib.Path(__file__).with_name('ep16_79_baseline_build_remote.py').read_text();p=subprocess.run(pre+['root@90.90.93.79','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=3900)
 pathlib.Path('ep16-79-baseline-build.transport.log').write_text(p.stdout+p.stderr);assert p.returncode==0,'Read-only audit failed: '+p.stderr[-1500:]
 obj=json.loads(p.stdout.splitlines()[-1]);pathlib.Path('ep16-79-baseline-build-result.json').write_text(json.dumps(obj,indent=2));print(json.dumps(obj))
if __name__=='__main__':main()
