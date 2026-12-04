import pathlib,runpy,subprocess,json
def main():
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
 pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 code=pathlib.Path(__file__).with_name('mx_prefetch_measure_remote.py').read_text();p=subprocess.run(pre+['root@90.90.93.81','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=3600)
 pathlib.Path('mx-prefetch-measure.transport.log').write_text(p.stdout+p.stderr);assert p.returncode==0,'Inspect saved receipt before retry: '+p.stderr[-1800:]
 obj=json.loads(p.stdout.splitlines()[-1]);pathlib.Path('mx-prefetch-measure-result.json').write_text(json.dumps(obj,indent=2));print(json.dumps(obj))
if __name__=='__main__':main()
