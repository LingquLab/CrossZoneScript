import pathlib,runpy,subprocess,json
def main():
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
 pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 code="CANDIDATE_REV='b1d6ceb198de86c17b5c174259d6de0755fe3213'\nCANDIDATE_ROOT='/root/deepep-build-validation/ep16-A-b1d6ceb198de-upstream-sdk-host79-v1'\nPREDECESSOR_ROOT='/root/deepep-build-validation/ep16-2x8p-b1d6ceb198de-host79-v1'\nBATCH=32\nCONCURRENT_BUILD_POLICY='No concurrent task build or diagnostic device run; original graph parameters and CPU affinity retained'\n"+pathlib.Path(__file__).with_name('A_upstream_sdk_bs32_remote.py').read_text();p=subprocess.run(pre+['root@90.90.93.79','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=1650)
 pathlib.Path('A-upstream-sdk-graph-BS32.transport.log').write_text(p.stdout+p.stderr);assert p.returncode==0,'Graph test stopped; inspect saved receipt: '+p.stderr[-1500:]
 obj=json.loads(p.stdout.splitlines()[-1]);pathlib.Path('A-upstream-sdk-graph-BS32-result.json').write_text(json.dumps(obj,indent=2));print(json.dumps(obj))
if __name__=='__main__':main()
