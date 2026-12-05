import pathlib,runpy,subprocess,json,argparse

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True);a=p.parse_args();stage=json.loads(pathlib.Path(a.args_file).read_text())['stage'];pins={'baseline':'3bcc45d9a1601d7e46a472120f4a5128f084d2b8','c1':'f134d22173c643f102a355575cb4bed6fb6bdb41'};rev=pins[stage]
 base='/root/deepep-build-validation/ep16-2x8p-';suffix='-host188-frozenA-v1';here=pathlib.Path(__file__).parent
 values=dict(CANDIDATE_REV=rev,CANDIDATE_ROOT=base+rev[:12]+suffix,PREDECESSOR_ROOT=None if stage=='baseline' else base+pins['baseline'][:12]+suffix,BATCH=32,CONCURRENT_BUILD_POLICY='No concurrent build or diagnostic on host188; frozen original A SDK; same-host 3bcc baseline then C1; independent host79 allowed',AUDIT_HELPERS={n:(here/'resources'/n).read_bytes() for n in ['crosshost_same_input_perf.py','source_first_logical_inputs.py']})
 code=''.join(k+'='+repr(v)+'\n' for k,v in values.items())+(here/'ep16_188_frozenA_bs32_remote.py').read_text()
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10'];r=subprocess.run(pre+['root@90.90.93.188','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=1550)
 pathlib.Path('host188-'+stage+'-BS32.transport.log').write_text(r.stdout+r.stderr)
 if r.stdout:
  result=json.loads(r.stdout.splitlines()[-1]);pathlib.Path('host188-'+stage+'-BS32.result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,separators=(',',':')))
 assert r.returncode==0,'Host188 test stopped; inspect saved receipt: '+r.stderr[-500:]
if __name__=='__main__':main()
