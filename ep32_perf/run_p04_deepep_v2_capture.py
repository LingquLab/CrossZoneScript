"""Run one fixed diagnostic mode only after both independent builds pass."""
import argparse,hashlib,json,pathlib,runpy,subprocess

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True);a=parser.parse_args();mode=json.loads(pathlib.Path(a.args_file).read_text())['mode'];assert mode in ['normal','pre-ready']
 here=pathlib.Path(__file__).parent;bundle=(here/'resources/ep16-preready-runner-v2-76048ce.bundle').read_bytes()
 code='RUNNER_BUNDLE='+repr(bundle)+'\nRUNNER_BUNDLE_SHA='+repr(hashlib.sha256(bundle).hexdigest())+'\nMODE='+repr(mode)+'\n'+(here/'p04_deepep_v2_capture_remote.py').read_text()
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 p=subprocess.run(pre+['root@90.90.93.79','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=1600);pathlib.Path('P04-v2-DeepEP-'+mode+'.transport.log').write_text(p.stdout+p.stderr)
 if p.stdout:
  result=json.loads(p.stdout.splitlines()[-1]);print(json.dumps(result,separators=(',',':')));assert result['status']=='P04_MODE_PASS','P0-4 stopped: '+str(result.get('error','inspect receipt'))[:350]
 assert p.returncode==0,'Capture transport failed; read saved receipt before any retry: '+p.stderr[-400:]
if __name__=='__main__':main()
