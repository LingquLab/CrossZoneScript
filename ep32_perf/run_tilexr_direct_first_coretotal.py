import pathlib,runpy,subprocess,json
def main():
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
 pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 code='TASKSTATS_SOURCE='+repr(pathlib.Path(__file__).with_name('tilexr_direct_first_taskstats_remote.py').read_text())+'\n'+'ANALYZER_SOURCE='+repr(pathlib.Path(__file__).with_name('tilexr79_analyze.py').read_text())+'\n'+pathlib.Path(__file__).with_name('tilexr_direct_first_coretotal_remote.py').read_text();p=subprocess.run(pre+['root@90.90.93.79','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=1650)
 pathlib.Path('tilexr-direct-first-coretotal.transport.log').write_text(p.stdout+p.stderr);assert p.returncode==0,'TileXR core-total stopped; inspect saved state: '+p.stderr[-1500:]
 obj=json.loads(p.stdout.splitlines()[-1]);pathlib.Path('tilexr-direct-first-coretotal-result.json').write_text(json.dumps(obj,indent=2));print(json.dumps(obj))
if __name__=='__main__':main()
