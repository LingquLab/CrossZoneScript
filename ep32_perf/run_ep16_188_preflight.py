import pathlib,subprocess,runpy,json

def main():
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 here=pathlib.Path(__file__).parent;code='CHECKER_SOURCE='+repr((here/'check_ep16_npu_status.py').read_text())+'\n'+(here/'ep16_188_preflight_remote.py').read_text();p=subprocess.run(pre+['root@90.90.93.188','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=360);pathlib.Path('ep16-188-preflight.transport.log').write_text(p.stdout+p.stderr)
 if p.stdout:print(json.dumps(json.loads(p.stdout.splitlines()[-1]),separators=(',',':')))
 assert p.returncode==0,'188 preflight failed, no launch: '+p.stderr[-600:]
if __name__=='__main__':main()
