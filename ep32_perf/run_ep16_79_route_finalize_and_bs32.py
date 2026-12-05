import pathlib,runpy,subprocess,json,argparse,sys

def main():
 here=pathlib.Path(__file__).parent;h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 p=subprocess.run(pre+['root@90.90.93.79','/usr/bin/python3 -'],input=(here/'ep16_79_route_finalize_existing_remote.py').read_text(),capture_output=True,text=True,timeout=210)
 pathlib.Path('route-existing-build-finalization.transport.log').write_text(p.stdout+p.stderr);assert p.returncode==0,'Existing build identity/resource finalization failed: '+p.stderr[-500:]
 result=json.loads(p.stdout.splitlines()[-1]);pathlib.Path('route-existing-build-finalization.json').write_text(json.dumps(result,indent=2))
 if result['status']!='EXISTING_BUILD_READY':print(json.dumps(result,separators=(',',':')));return
 args=pathlib.Path('route-bs32-args.json').resolve();args.write_text(json.dumps(dict(stage='P4RoutePairFirst',concurrent_build_policy='Wave1 Route-Pair-First compared with host79 fresh matrix BS32; frozen A SDK; no concurrent host79 build/diagnostic; existing wheel finalized without rebuild; other hosts independent')))
 sys.argv=[str(here/'run_ep16_79_fixed_candidate_bs32.py'),'--args-file',str(args)];runpy.run_path(str(here/'run_ep16_79_fixed_candidate_bs32.py'),run_name='__main__')
if __name__=='__main__':main()
