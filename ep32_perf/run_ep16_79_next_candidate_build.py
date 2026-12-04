import pathlib,runpy,subprocess,json,base64,hashlib,argparse

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file');args=parser.parse_args();values=json.loads(pathlib.Path(args.args_file).read_text()) if args.args_file else {};stage=values.get('stage');candidates={'P1bFix':('a5f503586a75c9205725350082a8b79f86328e3e','ep16-p1b-a5f5035.bundle'),'P2aFix':('481dfd1d0e2b96e64200019bb415567a7356b52b','ep16-p2a-481dfd1.bundle'),'P1b':('985d7af1eeb6460fe24070ed76e17366a0fa3fd4','ep16-p1b-985d7af.bundle'),'P2a':('4f89c3b6affedd836b83b2c62e4a7a4ac56fcab8','ep16-p2a-4f89c3b.bundle')};assert stage in candidates;rev,name=candidates[stage]
 here=pathlib.Path(__file__).parent;data=(here/'resources'/name).read_bytes();code='import base64\nCANDIDATE_REV='+repr(rev)+'\nBUNDLE_BYTES=base64.b64decode('+repr(base64.b64encode(data).decode())+')\nBUNDLE_SHA='+repr(hashlib.sha256(data).hexdigest())+'\n'+(here/'ep16_79_next_candidate_build_remote.py').read_text()
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10'];p=subprocess.run(pre+['root@90.90.93.79','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=2500);pathlib.Path('ep16-79-'+stage+'-build.transport.log').write_text(p.stdout+p.stderr)
 if p.stdout:print(json.dumps(json.loads(p.stdout.splitlines()[-1]),separators=(',',':')))
 assert p.returncode==0,'Build transport/script failed; read saved state before retry: '+p.stderr[-400:]
if __name__=='__main__':main()
