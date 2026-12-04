import pathlib,subprocess,hashlib,runpy,json,base64
REV='5393d0d6fb832bf8a6d0f5b67b925baeb809610c'
def main():
 bundle=pathlib.Path(__file__).with_name('resources')/'ep16-5393d0d6-from-341.bundle';data=bundle.read_bytes()
 code='import base64\nBUNDLE_BYTES=base64.b64decode('+repr(base64.b64encode(data).decode())+')\nBUNDLE_SHA='+repr(hashlib.sha256(data).hexdigest())+'\n'+pathlib.Path(__file__).with_name('ep16_539_build_remote.py').read_text()
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');pre=list(h['PRE'])+['-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 check="import pathlib,json;p=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5393d0d6fb83-v1');print(json.dumps({'receipt_exists':(p/'build-result.json').exists(),'source_exists':(p/'source').exists()}))"
 q=subprocess.run(pre+['root@90.90.93.81','/usr/bin/python3 -'],input=check,capture_output=True,text=True,timeout=30);assert q.returncode==0;state=json.loads(q.stdout);pathlib.Path('ep16-539-prebuild-state.json').write_text(json.dumps(state));assert not state['receipt_exists'] and not state['source_exists'],'Existing539 build state: inspect receipt, do not replay'
 p=subprocess.run(pre+['root@90.90.93.81','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=2900);pathlib.Path('ep16-539-build.transport.log').write_text(p.stdout+p.stderr)
 if p.stdout:print(json.dumps(json.loads(p.stdout.splitlines()[-1]),separators=(',',':')))
 assert p.returncode==0,'Build stopped; inspect saved539 receipt before retry: '+p.stderr[-500:]
if __name__=='__main__':main()
