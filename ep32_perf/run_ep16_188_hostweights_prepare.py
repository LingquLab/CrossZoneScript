import pathlib,runpy,subprocess,json,base64,hashlib

def main():
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');pre=list(h['PRE'])+['-o','ConnectTimeout=10','-o','ServerAliveInterval=10'];here=pathlib.Path(__file__).parent;b=(here/'resources/ep16-host-weights.bundle').read_bytes();code='import base64\nBUNDLE_BYTES=base64.b64decode('+repr(base64.b64encode(b).decode())+')\nBUNDLE_SHA='+repr(hashlib.sha256(b).hexdigest())+'\n'+(here/'ep16_188_hostweights_prepare_remote.py').read_text();p=subprocess.run(pre+['root@90.90.93.188','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=400);pathlib.Path('ep16-188-hostweights-prepare.log').write_text(p.stdout+p.stderr)
 if p.stdout:print(json.dumps(json.loads(p.stdout.splitlines()[-1]),separators=(',',':')))
 assert p.returncode==0,'Read new test-only preparation receipt before retry: '+p.stderr[-400:]
if __name__=='__main__':main()
