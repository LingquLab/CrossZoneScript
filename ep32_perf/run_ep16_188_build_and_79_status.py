import pathlib,subprocess,runpy,json,base64,hashlib,concurrent.futures

def main():
 here=pathlib.Path(__file__).parent;h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 def status79():
  code='CHECKER_SOURCE='+repr((here/'check_ep16_npu_status.py').read_text())+'\n'+(here/'ep16_188_preflight_remote.py').read_text().replace('90.90.93.188','90.90.93.79').replace('ep16-2x8p-5393d0d6fb83-host188-v1','ep16-host79-readonly-status-v1').replace('host188-mapped-boards','host79-mapped-boards')
  p=subprocess.run(pre+['root@90.90.93.79','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=360);pathlib.Path('ep16-host79-status.transport.log').write_text(p.stdout+p.stderr)
  if p.returncode:return {'host':'90.90.93.79','status':'UNKNOWN_QUERY_FAILED','error':p.stderr[-250:]}
  obj=json.loads(p.stdout.splitlines()[-1]);pathlib.Path('ep16-host79-status.json').write_text(json.dumps(obj,indent=2));return {'host':obj['host'],'sample_UTC':obj['sample_UTC'],'mapping_rows':obj['mapping_rows'],'physical_ids':obj['physical_ids'],'occupancy_exit':obj['occupancy_exit'],'safe_to_use_mapped':obj['safe_to_use_mapped'],'health_counts':obj['health_counts'],'logical_devices':obj.get('framework',{}).get('ACL_logical_count'),'torch_logical_devices':obj.get('framework',{}).get('torch_logical_count'),'cann':obj['cann'],'SDK_build':obj['SDK']['build'],'SDK_hash_verified':obj['SDK']['hashes_verified'],'root':obj['root'],'no_kernel_launch':True}
 def build188():
  base=pathlib.Path('ep16-341-source/candidate.bundle');assert base.is_file();data=(here/'resources/ep16-5393d0d6-from-341.bundle').read_bytes();b=base.read_bytes();code='import base64\nBASE_BUNDLE_BYTES=base64.b64decode('+repr(base64.b64encode(b).decode())+')\nBASE_BUNDLE_SHA='+repr(hashlib.sha256(b).hexdigest())+'\nBUNDLE_BYTES=base64.b64decode('+repr(base64.b64encode(data).decode())+')\nBUNDLE_SHA='+repr(hashlib.sha256(data).hexdigest())+'\n'+(here/'ep16_188_build_remote.py').read_text()
  p=subprocess.run(pre+['root@90.90.93.188','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=2900);pathlib.Path('ep16-host188-build.transport.log').write_text(p.stdout+p.stderr)
  obj=json.loads(p.stdout.splitlines()[-1]) if p.stdout else {'status':'UNKNOWN_TRANSPORT','error':p.stderr[-300:]};pathlib.Path('ep16-host188-build.json').write_text(json.dumps(obj,indent=2));return {'host':'90.90.93.188','exit':p.returncode,**{k:v for k,v in obj.items() if k in ['revision','root','status','phase','device_launch','error','first_errors','wheel_sha256','installed_package','cann_root','cann_compiler_version_info','python','run_dirty','fresh_run_JIT_cache_empty']}}
 with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
  f79=pool.submit(status79);f188=pool.submit(build188);a=f79.result();b=f188.result()
 out={'host79_readonly':a,'host188_build':b};t=json.dumps(out,separators=(',',':'));assert len(t.encode())<3950;print(t)
 assert b['exit']==0,'188 build failed; read saved receipt before retry'
if __name__=='__main__':main()
