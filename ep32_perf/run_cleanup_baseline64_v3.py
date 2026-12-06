import pathlib,runpy,subprocess,json,argparse

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True);a=p.parse_args();config=json.loads(pathlib.Path(a.args_file).read_text());batch=int(config['batch']);mode=config['smooth'];assert mode in ['shared','expert'];assert batch in [32,64,128];here=pathlib.Path(__file__).parent
 assert batch==64 and mode=='expert','BS64 parent baseline only; no automatic matrix expansion'
 previous=None
 values=dict(BATCH=batch,MODE=mode,PREDECESSOR=previous,FROZEN_LIBS={'libshmem_utils.so': '248153a6e17274986775f4712325b6770b82be8323a23122c1ee318d06d13c97', 'aclshmem_bootstrap_config_store.so': 'f70c93ae8abefe3b82435f6a9bd2b7c32423f5fb582c5d3cec9957ab9412f96e', 'aclshmem_bootstrap_uid.so': '3876c294f237fd15cbe82424008682c47209331191603aa3f2b6c884f1e79c74', 'libshmem.so': '2d72cabfe7b7ca37304ccaeee8fafa6f58a08d613c60583d94040610b68d83bb'},AUDIT_HELPERS={n:(here/'resources'/n).read_bytes() for n in ['fused_c939_baseline64_perf_entry.py','s2a_clock_observer.py']},CONCURRENT_BUILD_POLICY='Probe Quant fusedc93976d authorized BS64 parent strict profiler baseline with original clock graph; same-pin INT8 FP32-bit oracle, repeats3, frozen A SDK; no concurrent host79 build/device diagnostic')
 for name in ['test_ep_low_latency.py','test_dispatch.py','ep16_smooth_reference.py','test_ep16_smooth_reference.py','test_notify.py','combine_cases.py','notify_profile.py']:values['AUDIT_HELPERS']['tests/elastic/'+name]=(here/'resources/probe-quant-fused-c93976d'/name).read_bytes()
 remote=(here/'fused_c939_baseline64_perf_remote.py').read_text()
 runpy.run_path(str(here/'baseline64_contract.py'))['validate'](remote,batch,mode)
 remote=remote.replace("t=json.dumps(o,separators=(',',':'))","o['cleanup']=cleanup_result;t=json.dumps(o,separators=(',',':'))")
 cleanup=(here/'host79_authorized_cleanup_remote.py').read_text()
 code=cleanup+'\n'+''.join(k+'='+repr(v)+'\n' for k,v in values.items())+remote+"\nprint(json.dumps(dict(baseline=o,cleanup=cleanup_result),separators=(',',':')))\n"
 helper=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');assert helper.is_file(),'Validated SSH helper missing; no remote execution';h=runpy.run_path(str(helper));pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10'];r=subprocess.run(pre+['root@90.90.93.79','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=1700)
 pathlib.Path('cleanup-baseline64-v3-'+mode+'-BS'+str(batch)+'.transport.log').write_text(r.stdout+r.stderr)
 if r.stdout:
  result=json.loads(r.stdout.splitlines()[-1]);pathlib.Path('cleanup-baseline64-v3-'+mode+'-BS'+str(batch)+'.result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,separators=(',',':')))
 assert r.returncode==0,'Matrix group stopped; inspect saved receipt; no next BS: '+r.stderr[-500:]
if __name__=='__main__':main()
