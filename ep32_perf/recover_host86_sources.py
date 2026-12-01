"""Acquire public pinned Git objects on controller and transfer within green."""
import pathlib,json,subprocess,sys,runpy,hashlib,uuid,os
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parent))
import build_multi_candidates as b
import build_o1o5_candidate as boc

def main():
 cfg=boc.load_args()
 state=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829')
 series=state/'cann93-deepep-f958288f'
 old=json.loads((series/'cann93-multi-96c91b6a43-active.json').read_text())
 assert all(not v['CPU_build_pass'] for v in old['candidates'].values())
 receipt=pathlib.Path('source-recovery-once.json')
 with receipt.open('x') as f: json.dump({'old_batch':'cann93-multi-96c91b6a43','status':'CLAIMED'},f)
 m=runpy.run_path(str(state/'productfa10-performance-driver.py'))
 pre=list(m['PRE'])+['-o','ConnectTimeout=10','root@90.90.93.86']
 def remote(code,data=None):
  r=subprocess.run(pre+['python3 -c '+__import__('shlex').quote(code)],input=data,capture_output=True,timeout=60)
  assert r.returncode==0,'internal SSH operation failed'
  return r.stdout
 check="import pathlib,json,os; live=[]\nfor p in pathlib.Path('/proc').iterdir():\n if p.name.isdigit() and int(p.name)!=os.getpid():\n  try:\n   e=(p/'environ').read_bytes()\n   if b'DEEPEP_CANN93_EXPERIMENT=cpu-opt-' in e and (p/'stat').read_text().rsplit(')',1)[1].split()[0]!='Z': live.append(int(p.name))\n  except OSError: pass\nassert not live, 'active CPU build exists'\nfor label,tag in [('o3','7773abfc5d8f'),('o4','6fb0997aecb8'),('cq_tail','c4752b6e62c2')]:\n s=json.loads((pathlib.Path('/root/deepep-build-validation')/('cann93-'+label+'-'+tag)/'build-result.json').read_text());assert s['status']=='CPU_BUILD_FAILED_NO_DEVICE'\nprint('RECOVERY_CHECK_PASS')"
 remote(check)
 work=pathlib.Path('source-recovery-'+uuid.uuid4().hex[:10]);work.mkdir()
 repo=work/'objects.git'
 env=dict(os.environ);env['GIT_TERMINAL_PROMPT']='0'
 def git(args):
  r=subprocess.run(['git']+list(map(str,args)),capture_output=True,timeout=180,env=env)
  with (work/'git-operations.log').open('ab') as log: log.write(r.stdout+r.stderr)
  assert r.returncode==0,'controller Git operation failed (see local recovery log)'
  return r.stdout.decode().strip()
 git(['init','--bare',repo])
 bundles={}
 for c in cfg['candidates']:
  rev=c['revision'];label=c['label']
  git(['--git-dir',repo,'fetch','--no-tags',boc.DEFAULT_REPO,c['ref']])
  assert git(['--git-dir',repo,'rev-parse','FETCH_HEAD'])==rev
  assert git(['--git-dir',repo,'rev-parse',rev+'^'])==boc.DEFAULT_ANCESTOR
  git(['--git-dir',repo,'update-ref','refs/heads/'+label,rev])
  bundle=work/(label+'.bundle')
  git(['--git-dir',repo,'bundle','create',bundle.resolve(),'refs/heads/'+label])
  data=bundle.read_bytes();sha=hashlib.sha256(data).hexdigest()
  dest='/root/deepep-build-validation/source-recovery-6473-'+label+'-'+sha[:12]+'.bundle'
  code="import pathlib,sys,hashlib; p=pathlib.Path("+repr(dest)+"); data=sys.stdin.buffer.read(); assert hashlib.sha256(data).hexdigest()=="+repr(sha)+"; f=p.open('xb'); f.write(data); f.close()"
  remote(code,data);bundles[label]=dest
 cfg['source_bundles']=bundles
 cfg['receipt_id']='6473-host86-source-recovery-build-v1'
 # Builder reads the task args.json; write a dedicated copy beside an isolated source snapshot.
 import shutil
 snapshot=work/'execution/source'
 shutil.copytree(pathlib.Path(__file__).resolve().parent.parent,snapshot)
 (snapshot.parent/'args.json').write_text(json.dumps(cfg))
 r=subprocess.run([sys.executable,str(snapshot/'ep32_perf/build_multi_candidates.py')],timeout=7600)
 raise SystemExit(r.returncode)
if __name__=='__main__': main()
