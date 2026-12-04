import pathlib,runpy,subprocess,json
def main():
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
 pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 code='CASE_SOURCE='+repr(pathlib.Path(__file__).with_name('ep16_79_bs32_repeat_case_remote.py').read_text())+chr(10)+pathlib.Path(__file__).with_name('ep16_79_bs32_three_version_remote.py').read_text();p=subprocess.run(pre+['root@90.90.93.79','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=14800)
 pathlib.Path('ep16-79-bs32-three-version.transport.log').write_text(p.stdout+p.stderr);assert p.returncode==0,'Read-only audit failed: '+p.stderr[-1500:]
 obj=json.loads(p.stdout.splitlines()[-1]);pathlib.Path('ep16-79-bs32-three-version-result.json').write_text(json.dumps(obj,indent=2));print(json.dumps(obj))
if __name__=='__main__':main()
