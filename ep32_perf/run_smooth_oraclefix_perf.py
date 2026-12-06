import pathlib,runpy,subprocess,json,argparse

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True);a=p.parse_args();config=json.loads(pathlib.Path(a.args_file).read_text());batch=int(config['batch']);mode=config['smooth'];assert mode in ['shared','expert'];assert batch in [32,64,128];here=pathlib.Path(__file__).parent
 matrix='/root/deepep-build-validation/smooth-oraclefix-85c1bb5-perf-host79-20261206-v1';previous=None
 if mode=='expert' and batch==32:previous=matrix+'/shared/group-BS32/dispatch-state.json'
 if mode=='shared' and batch==64:previous=matrix+'/expert/group-BS32/dispatch-state.json'
 values=dict(BATCH=batch,MODE=mode,PREDECESSOR=previous,FROZEN_LIBS={'libshmem_utils.so': '248153a6e17274986775f4712325b6770b82be8323a23122c1ee318d06d13c97', 'aclshmem_bootstrap_config_store.so': 'f70c93ae8abefe3b82435f6a9bd2b7c32423f5fb582c5d3cec9957ab9412f96e', 'aclshmem_bootstrap_uid.so': '3876c294f237fd15cbe82424008682c47209331191603aa3f2b6c884f1e79c74', 'libshmem.so': '2d72cabfe7b7ca37304ccaeee8fafa6f58a08d613c60583d94040610b68d83bb'},AUDIT_HELPERS={n:(here/'resources'/n).read_bytes() for n in ['smooth_oraclefix_perf_entry.py','s2a_clock_observer.py']},CONCURRENT_BUILD_POLICY='Smooth maskfix7fbe583 authorized full original profiler and clock graph after six-group correctness and FP8 regression; same-pin INT8 FP32-bit oracle, repeats3, frozen A SDK; no concurrent host79 build/device diagnostic')
 for name in ['test_ep_low_latency.py','test_dispatch.py','ep16_smooth_reference.py','test_ep16_smooth_reference.py','test_notify.py','combine_cases.py','notify_profile.py']:values['AUDIT_HELPERS']['tests/elastic/'+name]=(here/'resources/smooth-oracle-85c1bb5'/name).read_bytes()
 code=''.join(k+'='+repr(v)+'\n' for k,v in values.items())+(here/'smooth_oraclefix_perf_remote.py').read_text()
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10'];r=subprocess.run(pre+['root@90.90.93.79','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=1550)
 pathlib.Path('smooth-oraclefix-perf-85c1bb5-'+mode+'-BS'+str(batch)+'.transport.log').write_text(r.stdout+r.stderr)
 if r.stdout:
  result=json.loads(r.stdout.splitlines()[-1]);pathlib.Path('smooth-oraclefix-perf-85c1bb5-'+mode+'-BS'+str(batch)+'.result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,separators=(',',':')))
 assert r.returncode==0,'Matrix group stopped; inspect saved receipt; no next BS: '+r.stderr[-500:]
if __name__=='__main__':main()
