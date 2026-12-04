REMOTE='"""在独立目录构建 PR #271 的固定块长版本，保存 Host/kernel 配对指纹；不启动设备 kernel。"""\nimport hashlib,json,os,re,shutil,subprocess,time,zipfile\nfrom pathlib import Path\nROOT=Path(\'/root/.cache/tilexr-pr271-f0e03742/build-1\')\nassert os.getuid()==0\narchive=ROOT/\'source.zip\';assert hashlib.sha256(archive.read_bytes()).hexdigest()==archive_sha\nreceipt={\'status\':\'RUNNING\',\'kernel_launch\':False,\'node\':node,\'root\':str(ROOT),\'pr_head\':\'e20a1fde39caac4100d35ff5a9cb915557abd13c\',\'cases\':[],\'stage\':\'EXTRACT\',\'started_unix\':time.time()}\nreceipt_path=ROOT/\'build-result.json\'\ndef save():receipt_path.write_text(json.dumps(receipt,indent=2))\ndef run(command,label,env,timeout=600):\n path=ROOT/(label+\'.log\')\n with path.open(\'wb\') as stream:p=subprocess.run(command,env=env,stdout=stream,stderr=subprocess.STDOUT,timeout=timeout)\n receipt[\'last_step\']={\'command\':command[:4],\'exit\':p.returncode,\'log\':str(path)};save()\n assert p.returncode==0,\'Target build failed; inspect saved \'+label+\' log before any retry\'\n return path\nsave()\ntry:\n extracted=ROOT/\'package\';extracted.mkdir(mode=0o700)\n with zipfile.ZipFile(archive) as package:\n  assert len(package.infolist())<10000 and sum(i.file_size for i in package.infolist())<100000000\n  for info in package.infolist():\n   relative=Path(info.filename);assert not relative.is_absolute() and \'..\' not in relative.parts\n   assert (info.external_attr>>16)&0o170000 in (0,0o100000,0o040000)\n   target=extracted/relative\n   if info.is_dir():target.mkdir(parents=True,exist_ok=True)\n   else:target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(package.read(info));target.chmod((info.external_attr>>16)&0o777 or 0o644)\n manifest=json.loads((extracted/\'manifest.json\').read_text());assert manifest[\'commit\']==receipt[\'pr_head\']\n original=extracted/\'source\'\n for relative,digest in manifest[\'source_files\'].items():assert hashlib.sha256((original/relative).read_bytes()).hexdigest()==digest\n benchmark=extracted/\'benchmark/benchmark.cpp\';assert hashlib.sha256(benchmark.read_bytes()).hexdigest()==manifest[\'benchmark_sha256\']\n source=ROOT/\'source-work\';shutil.copytree(original,source)\n cann=Path(\'/usr/local/Ascend/cann-9.2.0\');driver=Path(\'/usr/local/Ascend/driver\');shim=ROOT/\'driver-shim\'\n (shim/\'kernel\').mkdir(parents=True);(shim/\'lib64\').mkdir()\n headers=driver/\'kernel/inc\' if (driver/\'kernel/inc\').is_dir() else cann/\'aarch64-linux/include/driver\'\n assert (headers/\'ascend_hal.h\').is_file();(shim/\'kernel/inc\').symlink_to(headers,target_is_directory=True)\n for name in (\'driver\',\'common\'):\n  target=driver/\'lib64\'/name\n  if target.is_dir():(shim/\'lib64\'/name).symlink_to(target,target_is_directory=True)\n setup=\'source /usr/local/Ascend/cann-9.2.0/set_env.sh >/dev/null 2>&1\\nexec /usr/bin/env -0\'\n captured=subprocess.check_output([\'/bin/bash\',\'--noprofile\',\'--norc\',\'-c\',setup],timeout=20)\n env=dict(os.environ)\n for item in captured.split(b\'\\0\'):\n  if b\'=\' in item:\n   key,value=item.decode().split(\'=\',1)\n   if key in (\'PATH\',\'LD_LIBRARY_PATH\',\'PYTHONPATH\') or key.startswith((\'ASCEND_\',\'CANN_\',\'TOOLCHAIN_\')):env[key]=value\n env[\'ASCEND_HOME_PATH\']=str(cann);env[\'ASCEND_DRIVER_PATH\']=str(shim)\n env[\'LD_LIBRARY_PATH\']=\'/usr/local/mpich-4.1.3/lib:\'+str(driver/\'lib64/driver\')+\':\'+env.get(\'LD_LIBRARY_PATH\',\'\')\n build=ROOT/\'build\';header=source/\'src/collectives/kernels/alltoall_mem_common.h\'\n original_header=(original/\'src/collectives/kernels/alltoall_mem_common.h\').read_text()\n assert original_header.count(\'constexpr uint32_t kPeerBytes = 2048;\')==1\n receipt[\'stage\']=\'CONFIGURE\';save()\n run([\'cmake\',\'-S\',str(source),\'-B\',str(build),\'-DCMAKE_BUILD_TYPE=Release\',\'-DBUILD_TESTING=OFF\',\'-DTILEXR_BUILD_TESTS=OFF\',\'-DTILEXR_BUILD_UNITEST=OFF\',\'-DTILEXR_BUILD_EP=OFF\',\'-DTILEXR_BUILD_COLLECTIVES=ON\',\'-DTILEXR_COLLECTIVES_ENABLE_PROFILING=OFF\',\'-DTILEXR_COLLECTIVES_SOC_TYPE=Ascend950DT\',\'-DTILEXR_BUILD_RDMA=OFF\',\'-DCMAKE_INSTALL_LIBDIR=lib64\'],\'configure\',env,180)\n for total in (32768,1024,2048,4096,8192,16384,65536,131072):\n  peer=total//16;assert peer%32==0 and peer>=64 and 2*peer+96<196608\n  text=original_header.replace(\'constexpr uint32_t kPeerBytes = 2048;\',\'constexpr uint32_t kPeerBytes = \'+str(peer)+\';\')\n  header.write_text(text)\n  receipt.update(stage=\'BUILD_\'+str(total),active_total_bytes=total);save()\n  run([\'cmake\',\'--build\',str(build),\'-j\',\'8\'],\'build-\'+str(total),env,600)\n  prefix=ROOT/(\'install-\'+str(total))\n  run([\'cmake\',\'--install\',str(build),\'--prefix\',str(prefix)],\'install-\'+str(total),env,90)\n  library=prefix/\'lib64/libtilexr-collectives.so\';kernel=prefix/\'lib64/tilexr/kernels/tilexr_alltoall_mem_kernel.o\'\n  assert library.is_file() and kernel.is_file()\n  assert hashlib.sha256((source/\'src/collectives/kernels/tilexr_alltoall_mem_kernel.cpp\').read_bytes()).hexdigest()==manifest[\'source_files\'][\'src/collectives/kernels/tilexr_alltoall_mem_kernel.cpp\']\n  row={\'total_bytes_per_rank\':total,\'peer_bytes\':peer,\'prefix\':str(prefix),\'original_pr_shape\':total==32768,\'header_sha256\':hashlib.sha256(header.read_bytes()).hexdigest(),\'library_sha256\':hashlib.sha256(library.read_bytes()).hexdigest(),\'kernel_object_sha256\':hashlib.sha256(kernel.read_bytes()).hexdigest()}\n  if total==32768:assert row[\'header_sha256\']==manifest[\'source_files\'][\'src/collectives/kernels/alltoall_mem_common.h\']\n  receipt[\'cases\'].append(row);save()\n prefix=ROOT/\'install-32768\';executable=ROOT/\'pr271_benchmark\'\n receipt[\'stage\']=\'COMPILE_BENCHMARK\';save()\n run([\'/usr/local/mpich-4.1.3/bin/mpicxx\',\'-std=c++17\',\'-O2\',str(benchmark),\'-I\'+str(prefix/\'include\'),\'-I\'+str(cann/\'aarch64-linux/include\'),\'-L\'+str(prefix/\'lib64\'),\'-L\'+str(cann/\'lib64\'),\'-Wl,-rpath-link,\'+str(prefix/\'lib64\'),\'-Wl,-rpath-link,\'+str(cann/\'lib64\'),\'-Wl,-rpath-link,\'+str(driver/\'lib64/driver\'),\'-ltilexr-collectives\',\'-ltile-comm\',\'-lascendcl\',\'-ldl\',\'-o\',str(executable)],\'benchmark-build\',env,120)\n for relative,digest in manifest[\'source_files\'].items():assert hashlib.sha256((original/relative).read_bytes()).hexdigest()==digest\n receipt.update(status=\'PASS\',stage=\'TARGET_BUILD_COMPLETE\',benchmark=str(executable),benchmark_sha256=hashlib.sha256(executable.read_bytes()).hexdigest(),original_sources_unchanged=True,real_target_kernel_compilation=True,cann=\'9.2.0\',soc=\'Ascend950DT\')\n # Return short source evidence for the stock HCCL device-time reporting path.\n common=cann/\'tools/hccl_test/common/src/hccl_test_common.cc\';lines=common.read_text().splitlines();contracts=[]\n for name in (\'print_execution_time\',\'start_profile_device_time_if_needed\',\'end_profile_device_time_if_needed\'):\n  hits=[i for i,line in enumerate(lines) if \'HcclTest::\'+name+\'(\' in line]\n  for i in hits[:1]:\n   depth=0;begun=False;body=[]\n   for j in range(i,min(len(lines),i+160)):\n    body.append((j,lines[j]));depth+=lines[j].count(\'{\')-lines[j].count(\'}\')\n    if \'{\' in lines[j]:begun=True\n    if begun and depth==0:break\n   selected=[{\'line\':j+1,\'text\':line[:300]} for j,line in body if re.search(r\'only_device_exec_time|device.*time|time.*device|print.*time|return.*time|PROF\',line,re.I)][:6]\n   contracts.append({\'subject\':name,\'declaration_line\':i+1,\'selected_statements\':selected})\n if node==0:receipt[\'hccl_timing_contracts\']=contracts\nexcept BaseException as error:\n receipt.update(status=\'FAIL\',error_class=type(error).__name__,error_message=str(error)[:350])\nfinally:\n receipt[\'finished_unix\']=time.time();save()\nprint(json.dumps(receipt))\nif receipt[\'status\']!=\'PASS\':raise SystemExit(1)\n'
"""校验固定提交的公开源码包，并在两台服务器的独立目录构建；本阶段不运行 kernel。"""
import base64,concurrent.futures,contextlib,hashlib,json,logging,re,runpy,ssl,tempfile,time,urllib.request,warnings
from pathlib import Path
STATE=Path(tempfile.gettempdir())/'tilexr-validation-f0e03742/benchmark-newhosts-768m7k-1'
POINTER=STATE/'pr271-build-1.json'
ARCHIVE_SHA='cfea36474f4ceaac67455d8da764d9c520a147aa2c2631f32ae7db5771432416'
ARCHIVE_BLOB='98c6d3739097f0ab3e73de3aaa93fc1fd34c2f92'
ROOT='/root/.cache/tilexr-pr271-f0e03742/build-1'
assert re.fullmatch('[0-9a-f]{40}',PACKAGE_COMMIT)
assert not POINTER.exists(),'Build receipt exists; inspect saved effects before repeating the build'
receipt={'status':'PREPARING','kernel_launch':False,'package_commit':PACKAGE_COMMIT,'archive_sha256':ARCHIVE_SHA,'hosts':[],'root':ROOT}
POINTER.write_text(json.dumps(receipt))
local=Path('C:/Users/l00654177/Desktop/拓扑信息/pr271_alltoall');local.mkdir(parents=True,exist_ok=True)
receipt['result_directory']=str(local)
context=ssl._create_unverified_context();raw=None
for index,url in enumerate(('https://raw.githubusercontent.com/LingquLab/CrossZoneScript/'+PACKAGE_COMMIT+'/glm52/pr271_sources.zip','https://api.github.com/repos/LingquLab/CrossZoneScript/git/blobs/'+ARCHIVE_BLOB)):
 try:
  request=urllib.request.Request(url,headers={'User-Agent':'CrossZoneScript-pinned-validation','Accept':'application/vnd.github+json'})
  with urllib.request.urlopen(request,context=context,timeout=90) as response:data=response.read(8388609)
  assert len(data)<=8388608
  if index:
   item=json.loads(data);assert item['sha']==ARCHIVE_BLOB and item['encoding']=='base64';data=base64.b64decode(item['content'])
  assert hashlib.sha256(data).hexdigest()==ARCHIVE_SHA
  assert hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest()==ARCHIVE_BLOB
  raw=data;break
 except Exception:
  if index==1:raise RuntimeError('Pinned public source archive could not be fetched and verified') from None
assert raw is not None
archive=STATE/'pr271-sources-e20a1fde.zip';archive.write_bytes(raw)
clients=[]
with (local/'build-access.stderr').open('w',encoding='utf-8') as err,contextlib.redirect_stderr(err):
 warnings.filterwarnings('ignore',category=DeprecationWarning);logging.getLogger('paramiko').addHandler(logging.NullHandler());logging.getLogger('paramiko').propagate=False
 access=STATE/'benchmark_newhosts_access.py';assert hashlib.sha256(access.read_text().encode()).hexdigest()=='ed1dd10b684b00e79d7d8fbc63680bfa638305757a6c84d537cca6d9ae8c86bd';helpers=runpy.run_path(str(access))
 try:
  for host in helpers['TARGETS']:
   for attempt in range(3):
    try:client=helpers['connect'](host);client.get_transport().set_keepalive(20);clients.append(client);break
    except helpers['paramiko'].AuthenticationException:
     if attempt==2:raise
     time.sleep(10)
  def execute(node,code,label,timeout):
   compile(code,label,'exec');stdin,stdout,stderr=clients[node].exec_command('python3 -',timeout=timeout)
   stdin.write(code);stdin.flush();stdin.channel.shutdown_write();out=stdout.read();err=stderr.read();exit_code=stdout.channel.recv_exit_status()
   (local/(label+'-'+str(node)+'.stdout')).write_bytes(out);(local/(label+'-'+str(node)+'.stderr')).write_bytes(err)
   row={'host':helpers['TARGETS'][node],'exit':exit_code}
   if out.strip():
    try:row['result']=json.loads(out)
    except json.JSONDecodeError:row['stdout_json_valid']=False
   return row
  def prepare_and_build(node):
   code="from pathlib import Path\nimport json\np=Path("+repr(ROOT)+")\nassert not p.exists(),'Private build root exists; inspect it before repeating'\np.mkdir(mode=0o700,parents=True)\nprint(json.dumps({'status':'CREATED','kernel_launch':False}))\n"
   prepared=execute(node,code,'create-build-root',30);assert prepared['exit']==0
   sftp=clients[node].open_sftp()
   try:sftp.put(str(archive),ROOT+'/source.zip')
   finally:sftp.close()
   code='node='+repr(node)+'\narchive_sha='+repr(ARCHIVE_SHA)+'\n'+REMOTE
   return execute(node,code,'target-build',3300)
  receipt['status']='BUILDING';POINTER.write_text(json.dumps(receipt))
  with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
   futures=[pool.submit(prepare_and_build,node) for node in range(2)]
   for future in futures:
    row=future.result();receipt['hosts'].append(row);POINTER.write_text(json.dumps(receipt))
  receipt['status']='PASS' if all(r['exit']==0 and r.get('result',{}).get('status')=='PASS' for r in receipt['hosts']) else 'FAIL'
 finally:
  for client in clients:client.close()
  POINTER.write_text(json.dumps(receipt));(local/'build-controller-result.json').write_text(json.dumps(receipt,indent=2))
out=json.dumps(receipt);assert len(out.encode())<24000;print(out)
if receipt['status']!='PASS':raise SystemExit('PR271 build failed; inspect preserved build stage and logs without repeating compilation')
