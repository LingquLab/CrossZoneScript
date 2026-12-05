import pathlib,runpy,subprocess,json,argparse,hashlib,base64

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True);a=parser.parse_args();stage=json.loads(pathlib.Path(a.args_file).read_text())['stage']
 pins={'pending':('dacd448f3a13f5554f09d229819961beba8d7d9f','3bcc45d9a1601d7e46a472120f4a5128f084d2b8','ep16-pending-swap-dacd448.bundle'),'baseline':('3bcc45d9a1601d7e46a472120f4a5128f084d2b8','660564922eae609c609b11a92d0fb32a1584a52c','ep16-baseline-3bcc45d.bundle'),'c1':('f134d22173c643f102a355575cb4bed6fb6bdb41','3bcc45d9a1601d7e46a472120f4a5128f084d2b8','ep16-c1-receiver-payload-f134d22.bundle')};rev,parent,name=pins[stage]
 here=pathlib.Path(__file__).parent;data=(here/'resources'/name).read_bytes();checker=(here/'resources/check_npu_status_crosshost.py').read_bytes()
 values=dict(CANDIDATE_REV=rev,SOURCE_PARENT=parent,BUNDLE_BYTES=data,BUNDLE_SHA=hashlib.sha256(data).hexdigest(),CHECKER_BYTES=checker,FROZEN_LIBS={'libshmem_utils.so': '248153a6e17274986775f4712325b6770b82be8323a23122c1ee318d06d13c97', 'aclshmem_bootstrap_config_store.so': 'f70c93ae8abefe3b82435f6a9bd2b7c32423f5fb582c5d3cec9957ab9412f96e', 'aclshmem_bootstrap_uid.so': '3876c294f237fd15cbe82424008682c47209331191603aa3f2b6c884f1e79c74', 'libshmem.so': '2d72cabfe7b7ca37304ccaeee8fafa6f58a08d613c60583d94040610b68d83bb'})
 code=''.join(k+'='+repr(v)+'\n' for k,v in values.items())+(here/'ep16_188_frozenA_build_remote.py').read_text()
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 p=subprocess.run(pre+['root@90.90.93.188','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=2500);pathlib.Path('host188-'+stage+'-build.transport.log').write_text(p.stdout+p.stderr)
 if p.stdout:
  result=json.loads(p.stdout.splitlines()[-1]);print(json.dumps(result,separators=(',',':')));assert result['status']=='WHEEL_BUILT_INSTALLED_CPU_VERIFIED'
 assert p.returncode==0,'Build stopped; read saved state before retry: '+p.stderr[-500:]
if __name__=='__main__':main()
