import pathlib,runpy,subprocess,json,argparse

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file');args=parser.parse_args();v=json.loads(pathlib.Path(args.args_file).read_text()) if args.args_file else {};stage=v['stage'];pins={'P3NoIdentity':('b99b1101569e6e4677c6de5a8c86e520b78a48a2','4ddd8646ab238a7b7453809e89925b7638c5582c'),'P2b':('4ddd8646ab238a7b7453809e89925b7638c5582c','481dfd1d0e2b96e64200019bb415567a7356b52b'),'P1bFix':('a5f503586a75c9205725350082a8b79f86328e3e','ba1363dc2e836e3fa76e83be920e63e57f87a7cf'),'P2aFix':('481dfd1d0e2b96e64200019bb415567a7356b52b','a5f503586a75c9205725350082a8b79f86328e3e')};assert stage in pins;rev,prev=pins[stage];root='/root/deepep-build-validation/ep16-2x8p-'+rev[:12]+'-host79-v1';pred='/root/deepep-build-validation/ep16-2x8p-'+prev[:12]+'-host79-v1';here=pathlib.Path(__file__).parent
 code='CANDIDATE_REV='+repr(rev)+'\nCANDIDATE_ROOT='+repr(root)+'\nPREDECESSOR_ROOT='+repr(pred)+'\nBATCH=32\n'+(here/'ep16_79_bs32_candidate_remote.py').read_text()
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10'];p=subprocess.run(pre+['root@90.90.93.79','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=1550);pathlib.Path('ep16-79-'+stage+'-BS32.transport.log').write_text(p.stdout+p.stderr)
 if p.stdout:
  obj=json.loads(p.stdout.splitlines()[-1]);pathlib.Path('ep16-79-'+stage+'-BS32.result.json').write_text(json.dumps(obj,indent=2));print(json.dumps(obj,separators=(',',':')))
 assert p.returncode==0,'Stopped; inspect saved fixed candidate state before retry: '+p.stderr[-500:]
if __name__=='__main__':main()
