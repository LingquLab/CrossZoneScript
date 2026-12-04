import pathlib,runpy,subprocess,json,argparse
def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file');args=parser.parse_args();mode=json.loads(pathlib.Path(args.args_file).read_text())['mode'];assert mode in ['counts','timed']
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
 pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 code='MODE='+repr(mode)+'\n'+pathlib.Path(__file__).with_name('ep16_79_receiver_envelopes_capture_remote.py').read_text();p=subprocess.run(pre+['root@90.90.93.79','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=1600)
 pathlib.Path('ep16-79-receiver-envelopes-5307042-capture.transport.log').write_text(p.stdout+p.stderr);assert p.returncode==0,'Counter capture stopped; inspect saved receipt: '+p.stderr[-1500:]
 obj=json.loads(p.stdout.splitlines()[-1]);pathlib.Path('ep16-79-receiver-envelopes-5307042-capture-result.json').write_text(json.dumps(obj,indent=2));print(json.dumps(obj));assert obj.get('status')=='DIAGNOSTIC_CAPTURE_PASS','P0 capture did not pass; preserve receipt without replay'
if __name__=='__main__':main()
