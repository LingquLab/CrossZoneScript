import pathlib,runpy,subprocess,json,argparse
def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True);a=parser.parse_args();values=json.loads(pathlib.Path(a.args_file).read_text());host=values['host'];assert host in ['90.90.93.81','90.90.93.188']
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 code='HOST='+repr(host)+'\nEVIDENCE='+repr(values['evidence'])+'\n'+pathlib.Path(__file__).with_name('ep16_crosshost_selector_audit_remote.py').read_text();p=subprocess.run(pre+['root@'+host,'/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=300)
 pathlib.Path('crosshost-'+host+'-selector-audit.transport.log').write_text(p.stdout+p.stderr);assert p.returncode==0,'Read-only preflight transport failed: '+p.stderr[-500:]
 result=json.loads(p.stdout.splitlines()[-1]);pathlib.Path('crosshost-'+host+'-selector-audit.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,separators=(',',':')))
if __name__=='__main__':main()
