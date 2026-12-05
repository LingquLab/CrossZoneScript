import pathlib,runpy,subprocess,json,hashlib,shlex

def main():
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 code=pathlib.Path(__file__).with_name('ep16_188_frozen_sdk_unpack_recovery_remote.py').read_text()
 p=subprocess.run(pre+['root@90.90.93.188',shlex.join(['/usr/bin/python3','-c',code])],capture_output=True,text=True,timeout=240)
 pathlib.Path('host188-frozen-sdk-unpack-recovery.transport.log').write_text(p.stdout+p.stderr)
 assert p.returncode==0,'SDK recovery stopped; preserve saved effects: '+p.stderr[-500:]
 obj=json.loads(p.stdout.splitlines()[-1]);print(json.dumps(obj,separators=(',',':')))
if __name__=='__main__':main()
