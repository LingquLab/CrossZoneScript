import pathlib,runpy,subprocess,json,base64,hashlib,concurrent.futures

def main():
 here=pathlib.Path(__file__).parent;h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 def execute(label,code,timeout):
  p=subprocess.run(pre+['root@90.90.93.79','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=timeout);pathlib.Path('ep16-79-'+label+'.transport.log').write_text(p.stdout+p.stderr)
  obj=json.loads(p.stdout.splitlines()[-1]) if p.stdout else {'status':'TRANSPORT_OR_SCRIPT_FAILED','error':p.stderr[-400:]};pathlib.Path('ep16-79-'+label+'.result.json').write_text(json.dumps(obj,indent=2));return {'exit':p.returncode,**obj}
 test="CANDIDATE_REV='a5f503586a75c9205725350082a8b79f86328e3e'\nCANDIDATE_ROOT='/root/deepep-build-validation/ep16-2x8p-a5f503586a75-host79-v1'\nPREDECESSOR_ROOT='/root/deepep-build-validation/ep16-2x8p-ba1363dc2e83-host79-v1'\nBATCH=32\n"+(here/'ep16_79_bs32_candidate_remote.py').read_text();data=(here/'resources/ep16-p2a-481dfd1.bundle').read_bytes();build="import base64\nCANDIDATE_REV='481dfd1d0e2b96e64200019bb415567a7356b52b'\nBUNDLE_BYTES="base64.b64decode('+repr(base64.b64encode(data).decode())+')\nBUNDLE_SHA='+repr(hashlib.sha256(data).hexdigest())+'\n'+(here/'ep16_79_next_candidate_build_remote.py').read_text()
 with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
  a=pool.submit(execute,'P1bFix-BS32',test,1550);b=pool.submit(execute,'P2aFix-build',build,2500);test_result=a.result();build_result=b.result()
 selected={k:v for k,v in test_result.items() if k in ['exit','status','run_root','B','M','world']};r=test_result.get('run',{});selected['run']={k:v for k,v in r.items() if k in ['status','correctness','exit','post_idle','statistics','clock_acceptance','tail_samples','rank_count','error','first_errors']}
 out={'host':'90.90.93.79','P1bFix_BS32':selected,'P2aFix_build':{k:v for k,v in build_result.items() if k in ['exit','revision','root','status','phase','error','first_errors','wheel_sha256','python','package_selected_by_test','cpu_affinity','nice','run_dirty']},'full_receipts_saved':True};s=json.dumps(out,separators=(',',':'));assert len(s.encode())<3700;print(s)
if __name__=='__main__':main()
