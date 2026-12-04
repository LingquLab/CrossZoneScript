import pathlib,runpy,subprocess,json,argparse
def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file');args=parser.parse_args();mode=json.loads(pathlib.Path(args.args_file).read_text())['mode'];assert mode in ['counts','timed']
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
 pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 here=pathlib.Path(__file__).parent;helpers={name:(here/'resources'/name).read_bytes() for name in ['source_first_input_audit.py','source_first_logical_inputs.py']}
 code='AUDIT_HELPERS='+repr(helpers)+'\n'+'MODE='+repr(mode)+'\n'+pathlib.Path(__file__).with_name('ep16_79_source_first_capture_remote.py').read_text();p=subprocess.run(pre+['root@90.90.93.79','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=1600)
 pathlib.Path('ep16-79-source-first-de508ad-'+mode+'-capture.transport.log').write_text(p.stdout+p.stderr)
 obj=json.loads(p.stdout.splitlines()[-1]);pathlib.Path('ep16-79-source-first-de508ad-'+mode+'-capture-result.json').write_text(json.dumps(obj,indent=2));print(json.dumps(obj,separators=(',',':')));assert p.returncode==0,'Capture stopped; '+str(obj.get('error','inspect saved receipt'))[:500];assert obj.get('status')=='DIAGNOSTIC_CAPTURE_PASS','P0 capture did not pass; preserve receipt without replay'
if __name__=='__main__':main()
