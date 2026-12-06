import pathlib,runpy,subprocess,json,base64,hashlib

def main():
 here=pathlib.Path(__file__).parent
 rev='b8c2f426fe0b0add9e7157eef4e815d6ba1d4739'
 data=(here/'resources/ep16-smooth-stage-profile-b8c2f42.bundle').read_bytes()
 preflight=(here/'ep16_79_s2b_zero_preflight.py').read_text().replace('ep16-s2b-zero-f725dd9-preflight-host79-v1','ep16-smooth-stage-profile-b8c2f42-preflight-host79-v1')
 preflight=preflight.replace('build=exe in', "build=('test_ep_low_latency.py' in cmd or 'smooth_oraclefix_perf_entry.py' in cmd or 'polish_noprof_input_audit.py' in cmd) or exe in")
 preflight+=(here/'smooth_stage_profile_mapping_gate.py').read_text()
 core=(here/'ep16_79_next_candidate_build_remote.py').read_text().replace("bundle,'refs/heads/candidate'","bundle,'HEAD'").replace("DEEPEP_LL_REFERENCE_PROFILE='OFF'","DEEPEP_LL_REFERENCE_PROFILE='ON'")
 post=(here/'ep16_79_s2b_zero_postbuild.py').read_text().replace('3bcc45d9a1601d7e46a472120f4a5128f084d2b8','00c508b0af8eadf915a0bfab2f079c47d905ca83')
 post+=(here/'smooth_stage_profile_identity_postbuild.py').read_text()
 code=preflight+'\nimport base64\nCANDIDATE_REV='+repr(rev)+'\nBUNDLE_BYTES=base64.b64decode('+repr(base64.b64encode(data).decode())+')\nBUNDLE_SHA='+repr(hashlib.sha256(data).hexdigest())+'\n'+core+'\nassert s["status"]=="WHEEL_BUILT_INSTALLED_CPU_VERIFIED", "Build failed; stop and inspect saved evidence"\n'+post
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
 pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 r=subprocess.run(pre+['root@90.90.93.79','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=2500)
 pathlib.Path('smooth-stage-profile-b8c-build.transport.log').write_text(r.stdout+r.stderr)
 if r.stdout:
  o=json.loads(r.stdout.splitlines()[-1]);print(json.dumps(o,separators=(',',':')))
 assert r.returncode==0,'Smooth stage profile build stopped; inspect saved evidence; no device or retry'
if __name__=='__main__':main()
