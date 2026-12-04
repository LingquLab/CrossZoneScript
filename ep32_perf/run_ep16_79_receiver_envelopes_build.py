import pathlib,runpy,subprocess,json,hashlib

def main():
 here=pathlib.Path(__file__).parent;data=(here/'resources/ep16-receiver-envelopes-5307042.bundle').read_bytes();prefix=''.join(k+'='+repr(v)+chr(10) for k,v in {'CANDIDATE_REV':'53070423684ab3e7bb62c346b6ea58c767e68c15','BUNDLE_BYTES':data,'BUNDLE_SHA':hashlib.sha256(data).hexdigest()}.items())
 guard="""import pathlib,json
p=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-28d037d36dd9-host79-v1/dispatch-state.json');s=json.loads(p.read_text()) if p.exists() else {};rows=s.get('runs',[]);r=rows[-1] if rows else {}
if s.get('status') not in ['PASSED_32','PASS'] or r.get('status')!='PASS':
 print(json.dumps({'status':'DEFER_COUNTER_BUILD','P4_status':s.get('status'),'P4_run':{k:v for k,v in r.items() if k in ['B','status','exit','post_idle','error','first_errors']},'no_build_or_device_launch':True},separators=(',',':')));raise SystemExit(0)
"""
 code=guard+prefix+(here/'ep16_79_receiver_envelopes_build_remote.py').read_text();h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10'];p=subprocess.run(pre+['root@90.90.93.79','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=2500);pathlib.Path('ep16-79-receiver-envelopes-5307042-build.transport.log').write_text(p.stdout+p.stderr)
 if p.stdout:
  result=json.loads(p.stdout.splitlines()[-1]);print(json.dumps(result,separators=(',',':')));assert result.get('status')=='WHEEL_BUILT_INSTALLED_CPU_VERIFIED','P0 build did not pass; preserve receipt'
 assert p.returncode==0,'P0 preparation failed; read saved receipt before retry: '+p.stderr[-500:]
if __name__=='__main__':main()
