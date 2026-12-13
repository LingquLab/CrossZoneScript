"""Host-side deployment and no-NPU preflight inside an existing container."""
import hashlib,json,pathlib,subprocess
ROOT=pathlib.Path(__file__).parent
CANN='/usr/local/Ascend/cann-9.3.0.P257'

def command(argv,timeout=30):
 p=subprocess.run(argv,capture_output=True,text=True,timeout=timeout)
 assert p.returncode==0,p.stderr[-2200:];return p.stdout

def main():
 cfg=json.loads((ROOT/'deployment-input.json').read_text())
 c=json.loads(command(['docker','inspect','openeuler-vllm-ascend-26.3.0.B063']))[0]
 assert c['State']['Running'] and c['HostConfig']['NetworkMode']=='host','Existing container must use host networking'
 command(['docker','exec','openeuler-vllm-ascend-26.3.0.B063','mkdir','-p',str(ROOT)])
 for name,digest in cfg['script_hashes'].items():
  assert hashlib.sha256((ROOT/name).read_bytes()).hexdigest()==digest,name
  command(['docker','cp',str(ROOT/name),'openeuler-vllm-ascend-26.3.0.B063:'+str(ROOT/name)])
 for row in cfg['builds']:
  p=ROOT/(row['branch']+'-prepared.tar.gz');assert hashlib.sha256(p.read_bytes()).hexdigest()==row['archive_sha256']
  command(['docker','cp',str(p),'openeuler-vllm-ascend-26.3.0.B063:'+str(p)],45)
 command(['docker','exec','openeuler-vllm-ascend-26.3.0.B063','python3',str(ROOT/'extract_prepared.py')],60)
 r=json.loads(command(['docker','exec','openeuler-vllm-ascend-26.3.0.B063','bash','-c','. '+CANN+'/set_env.sh >/dev/null 2>&1 && exec python3 '+str(ROOT/'verify_server.py')],110))
 r['container_id']=c['Id'][:12]
 r['coordinator_files']=[str(p) for p in pathlib.Path('/tmp/mindie-npu-coordinator').glob('**/*') if p.is_file()][:40]
 print(json.dumps(r))

if __name__=='__main__':main()
