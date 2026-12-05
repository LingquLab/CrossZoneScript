import pathlib,runpy,subprocess,json,base64

def main():
 here=pathlib.Path(__file__).parent;manifest=json.loads((here/'resources/tilexr-direct-first-resources.json').read_text());data={name:base64.b64encode((here/'resources'/name).read_bytes()).decode() for name in manifest['resources']};code='RESOURCE_MANIFEST='+repr(manifest)+'\nRESOURCE_BYTES='+repr(data)+'\n'+(here/'tilexr_direct_first_build_remote.py').read_text()
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 p=subprocess.run(pre+['root@90.90.93.79','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=2900);pathlib.Path('tilexr-direct-first-build.transport.log').write_text(p.stdout+p.stderr)
 if p.stdout:print(json.dumps(json.loads(p.stdout.splitlines()[-1]),separators=(',',':')))
 assert p.returncode==0,'Build failed; read saved receipt before retry: '+p.stderr[-500:]
if __name__=='__main__':main()
