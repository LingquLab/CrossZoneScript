import pathlib,runpy,subprocess,json,base64,hashlib

def main():
 here=pathlib.Path(__file__).parent
 rev='02b0afd348b32c85e7254d1515a92ce089e4d9ca'
 data=(here/'resources/ep16-core16x40-02b0afd.bundle').read_bytes()
 preflight=(here/'ep16_79_s2b_zero_preflight.py').read_text().replace('ep16-s2b-zero-f725dd9-preflight-host79-v1','ep16-core16x40-02b0afd-preflight-host79-v1')
 preflight=preflight.replace("'--wait-timeout','120'","'--wait-timeout','0'")
 preflight=preflight.replace('build=exe in', "build=('test_ep_low_latency.py' in cmd or 'smooth_oraclefix_perf_entry.py' in cmd or 'polish_noprof_input_audit.py' in cmd) or exe in")
 preflight+=(here/'core16x40_mapping_gate.py').read_text()
 core=(here/'ep16_79_next_candidate_build_remote.py').read_text().replace("bundle,'refs/heads/candidate'","bundle,'HEAD'")
 post=(here/'ep16_79_s2b_zero_postbuild.py').read_text().replace('3bcc45d9a1601d7e46a472120f4a5128f084d2b8','c93976d418b96ab41a710fe754ca38509233dd95')
 post+=(here/'core16x40_identity_postbuild.py').read_text()
 artifact=json.loads((here/'resources/c939-bs64-v3-artifact-audit.json').read_text())
 admission=(here/'artifact_build_contract.py').read_text()+'\nARTIFACT_AUDIT='+repr(artifact)+'\n'+(here/'core16x40_artifact_preflight.py').read_text()
 cleanup=(here/'host79_authorized_cleanup_remote.py').read_text()
 post+="\ns.update(prerequisite_artifact_status='PASS',historical_baseline_wrapper_status=parent_wrapper['status'],historical_baseline_post_idle=parent_wrapper['runs'][0].get('post_idle'),cleanup_evidence_root=CLEANUP_EVIDENCE_ROOT,cleanup_actions=cleanup_result['actions']);save();print(json.dumps({k:v for k,v in s.items() if k!='source_dirty_after'},separators=(',',':')))\n"
 code=admission+'\n'+cleanup+'\nvalidate_idle(after)\n'+preflight+'\nimport base64\nCANDIDATE_REV='+repr(rev)+'\nBUNDLE_BYTES=base64.b64decode('+repr(base64.b64encode(data).decode())+')\nBUNDLE_SHA='+repr(hashlib.sha256(data).hexdigest())+'\n'+core+'\nassert s["status"]=="WHEEL_BUILT_INSTALLED_CPU_VERIFIED", "Build failed; stop and inspect saved evidence"\n'+post
 helper=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');assert helper.is_file(),'Validated SSH helper missing; no remote execution';h=runpy.run_path(str(helper))
 pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 r=subprocess.run(pre+['root@90.90.93.79','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=2500)
 pathlib.Path('core16x40-02b-build.transport.log').write_text(r.stdout+r.stderr)
 if r.stdout:
  o=json.loads(r.stdout.splitlines()[-1]);print(json.dumps(o,separators=(',',':')))
 assert r.returncode==0,'Quant pipeline build stopped; inspect saved evidence; no device or retry'
if __name__=='__main__':main()
