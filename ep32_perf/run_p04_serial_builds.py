"""Pinned build-only P0-4 runner; never bootstraps or launches Dispatch."""
import base64,hashlib,json,pathlib,runpy,subprocess

def main():
 here=pathlib.Path(__file__).parent;manifest=json.loads((here/'resources/p04-tilexr-resources.json').read_text())
 parameters={'DEEP_BUILD_SOURCE':(here/'p04_deepep_build_remote.py').read_text(),'DEEP_BUNDLE':(here/'resources/ep16-preready-e7ce3df.bundle').read_bytes(),'TILE_BUILD_SOURCE':(here/'p04_tilexr_build_remote.py').read_text(),'TILE_MANIFEST':manifest,'TILE_RESOURCES':{name:base64.b64encode((here/'resources'/name).read_bytes()).decode() for name in manifest['resources']}}
 code=''.join(name+'='+repr(value)+'\n' for name,value in parameters.items())+(here/'p04_serial_builds_remote.py').read_text()
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 p=subprocess.run(pre+['root@90.90.93.79','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=6500)
 pathlib.Path('p04-e7ce3df-08449b9-builds.transport.log').write_text(p.stdout+p.stderr)
 if p.stdout:
  result=json.loads(p.stdout.splitlines()[-1]);print(json.dumps(result,separators=(',',':')));assert result['status']=='BOTH_BUILT_NO_DISPATCH','Build stopped: '+str(result.get('error','read saved component receipt'))[:450]
 assert p.returncode==0,'Build transport failed; inspect state, no replay: '+p.stderr[-400:]
if __name__=='__main__':main()
