import pathlib,json,hashlib,subprocess,ipaddress,os,shlex,importlib.util,sys,inspect
# Confirm the previous run is gone without signalling any process.
old_cache=b'EP_JIT_CACHE_DIR=/root/deepep-test-validation/minimal-native-all93-22cd1887d329/jit-cache'
old_live=[]
for q in pathlib.Path('/proc').iterdir():
 if not q.name.isdigit() or int(q.name)==os.getpid():continue
 try:
  env=(q/'environ').read_bytes().split(b'\0');cmd=(q/'cmdline').read_bytes()
  if old_cache in env or b'/root/deepep-test-validation/minimal-native-all93-22cd1887d329/guard_entry.py' in cmd:old_live.append(int(q.name))
 except FileNotFoundError:pass
 except PermissionError:raise AssertionError('Cannot verify previous process state')
assert not old_live,old_live
r=pathlib.Path(RUN_ROOT);r.mkdir(parents=True,exist_ok=False)
for n in ('jit-cache','logs/ascend','logs/shmem','guard-evidence'): (r/n).mkdir(parents=True,exist_ok=True)
b=pathlib.Path('/root/deepep-build-validation/cann93-all-source-5ce4548d');v=json.loads((b/'build-result.json').read_text());assert v['status']=='FRESH_CANN93_SHMEM_NATIVE_RUNTIME_CPU_PASS' and v['wheel_sha256']==WHEEL_SHA
assert hashlib.sha256(pathlib.Path(v['wheel']).read_bytes()).hexdigest()==WHEEL_SHA
assert v['CPU']['bundled_libraries']==EXPECTED['CPU']['bundled_libraries']
assert not pathlib.Path('/etc/hccl_rootinfo.json').exists()
x=pathlib.Path('/var/run/ascend-topologyd/virtualTopology.xml');assert hashlib.sha256(x.read_bytes()).hexdigest()==XML_HASH
launcher=b/'source/tests/elastic/test_ep_low_latency.py';assert hashlib.sha256(launcher.read_bytes()).hexdigest()=='9e526dc5e2ae84e46520bfb45ba880e83ba8359cde8a86c54273beaa7143e482'
gids=[]
for hca in sorted(pathlib.Path('/sys/class/infiniband').glob('hrn5*')):
 port=hca/'ports/1';ip=ipaddress.IPv6Address((port/'gids/1').read_text().strip());assert int(ip) and not ip.ipv4_mapped and not ip.is_link_local
 assert 'ACTIVE' in (port/'state').read_text();indices=[]
 for p in (port/'gids').iterdir():
  try:
   if ipaddress.IPv6Address(p.read_text().strip())==ip:indices.append(int(p.name))
  except (OSError,ValueError):pass
 assert sorted(indices)==[1];gids.append({'HCA':hca.name,'GID_index':1,'IPv6':str(ip)})
assert len(gids)==8
for name in ('/proc/net/tcp','/proc/net/tcp6'):
 for line in pathlib.Path(name).read_text().splitlines()[1:]:
  z=line.split();assert not (z[3]=='0A' and int(z[1].rsplit(':',1)[1],16) in (19090,19091)),'Control port busy'
# Preserve the installed guard and verify the private candidate before admission.
original=pathlib.Path(BASE_GUARD)
assert hashlib.sha256(original.read_bytes()).hexdigest()==BASE_SHA
private=r/'private-guard';private.mkdir()
for name,text in GUARD_FILES.items():
 assert pathlib.Path(name).name==name
 (private/name).write_bytes(text.encode('utf-8'))
for name,sha in GUARD_HASHES.items():assert hashlib.sha256((private/name).read_bytes()).hexdigest()==sha
assert (private/'guard_before.py').read_bytes()==original.read_bytes()
import ast
old=ast.parse(original.read_text());new=ast.parse((private/'guard.py').read_text())
for name in ('OwnedSession','Guard'):
 a=next(n for n in old.body if isinstance(n,ast.ClassDef) and n.name==name)
 bnode=next(n for n in new.body if isinstance(n,ast.ClassDef) and n.name==name)
 assert ast.dump(a,include_attributes=False)==ast.dump(bnode,include_attributes=False),name
p=subprocess.run([AGENT_PYTHON,'-S','-m','unittest','-v','test_identity_race','test_guard','test_admission'],cwd=str(private),capture_output=True,text=True,timeout=45)
(private/'offline-tests.stdout').write_text(p.stdout);(private/'offline-tests.stderr').write_text(p.stderr)
assert p.returncode==0,p.stderr[-1500:]
assert 'Ran 30 tests' in p.stderr and '\nOK\n' in p.stderr
assert hashlib.sha256(original.read_bytes()).hexdigest()==BASE_SHA
assert subprocess.check_output(['git','-C',str(b/'source'),'rev-parse','HEAD'],text=True).strip()=='433ecd2a25a34c82fd4f77668c4f722dace03cfe'
assert subprocess.check_output(['git','-C',str(b/'source/third-party/shmem'),'rev-parse','HEAD'],text=True).strip()=='b41a8fa560b03ddfd9001052cd6002c6a28de809'
guard=private/'guard.py';assert hashlib.sha256(guard.read_bytes()).hexdigest()==CANDIDATE_SHA
assert hashlib.sha256(guard.read_bytes()).hexdigest()==CANDIDATE_SHA
sys.path.insert(0,str(guard.parent));spec=importlib.util.spec_from_file_location('guard_cpu_contract',str(guard));module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module;spec.loader.exec_module(module)
assert 'probe' in inspect.signature(module.Guard).parameters;assert callable(module.snapshot) and callable(module.main)
(r/'expected-build.json').write_text(json.dumps(EXPECTED,indent=2));(r/'cpu_identity.py').write_text(CPU_SCRIPT)
args=[v['python'],str(launcher),'--backend','rdma','--group-backend','tcpstore','--num-nodes','2','--num-processes','16','--node-rank',str(NODE_RANK),'--master-addr','90.90.93.83','--master-port','19090','--shmem-ip-port','tcp://90.90.93.83:19091','--num-tokens','32','--num-max-tokens-per-rank','32','--hidden','3584','--num-topk','8','--num-experts','384','--dtype','fp8','--fp8-scale-dtype','int32','--route','normal','--seed','20261128','--do-cpu-sync','0','--correctness-repeats','1','--dispatch-only','--skip-perf-test','--trace-ops','--output',str(r/'correctness-result.json'),'--output-dir',str(r/'results'),'--run-name','native-'+NONCE]
shell='#!/bin/bash\nset -eo pipefail\nunset LD_PRELOAD PYTHONPATH SHMEM_ROOT RANK WORLD_SIZE LOCAL_RANK LOCAL_WORLD_SIZE TORCHELASTIC_RUN_ID ASCEND_HOME_PATH ASCEND_TOOLKIT_HOME ASCEND_OPP_PATH\nexport PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin\nexport LD_LIBRARY_PATH=/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\nset -u\nunset LD_PRELOAD PYTHONPATH SHMEM_ROOT RANK WORLD_SIZE LOCAL_RANK LOCAL_WORLD_SIZE TORCHELASTIC_RUN_ID\nulimit -Sn 65536\n'
exports={'MINIMAL_RUN_ROOT':str(r),'EP_JIT_CACHE_DIR':str(r/'jit-cache'),'EP_JIT_PRINT_COMPILER_COMMAND':'1','ASCEND_RT_VISIBLE_DEVICES':','.join(map(str,range(16))),'DEEPEP_LL_BACKEND':'rdma','MASTER_ADDR':'90.90.93.83','PYTHONDONTWRITEBYTECODE':'1','SHMEM_LOG_TO_STDOUT':'1','SHMEM_LOG_PATH':str(r/'logs/shmem'),'ASCEND_PROCESS_LOG_PATH':str(r/'logs/ascend')}
for k,value in exports.items():shell+='export '+k+'='+shlex.quote(value)+'\n'
shell+='export LD_LIBRARY_PATH='+shlex.quote(v['CPU']['package']+'/.libs')+':"$LD_LIBRARY_PATH"\n'
shell+=shlex.join([v['python'],str(r/'cpu_identity.py')])+'\nif [ "${1:-}" = "--cpu-preflight" ]; then exit 0; fi\nexec '+shlex.join(args)+'\n'
(r/'launch.sh').write_text(shell);subprocess.run(['/bin/bash','-n',str(r/'launch.sh')],check=True,timeout=15)
entry='CANDIDATE_SHA='+repr(CANDIDATE_SHA)+'\nBASE_GUARD='+repr(str(guard))+'\nRUN_ROOT='+repr(str(r))+'\nXML_HASH='+repr(XML_HASH)+'\n'+GUARD_ENTRY
compile(entry,str(r/'guard_entry.py'),'exec');(r/'guard_entry.py').write_text(entry)
p=subprocess.run(['/bin/bash','--noprofile','--norc',str(r/'launch.sh'),'--cpu-preflight'],capture_output=True,text=True,timeout=90);(r/'cpu-preflight.stdout').write_text(p.stdout);(r/'cpu-preflight.stderr').write_text(p.stderr)
assert p.returncode==0,p.stderr[-800:];identity=json.loads(p.stdout.splitlines()[-1]);assert identity['CPU_PASS'] and not identity['NPU_initialized']
assert not any((r/'jit-cache').iterdir())
print(json.dumps({'CPU_PASS':True,'root':str(r),'python':v['python'],'guard':str(r/'guard_entry.py'),'guard_sha256':hashlib.sha256((r/'guard_entry.py').read_bytes()).hexdigest(),'launcher':str(r/'launch.sh'),'argv':args,'GIDs':gids,'identity':identity,'ownership_unchanged':True,'offline_test_count':30,'candidate_sha256':CANDIDATE_SHA}))
