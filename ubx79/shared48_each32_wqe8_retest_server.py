"""仅清理当前占卡任务的可确认启动树，复用已验证构建补测一个档位。"""
import importlib.util
import json
import os
import pathlib
import shlex
import signal
import sys
import time

ROOT=pathlib.Path('/root/ubx79-shared48-each16-7efede6-ELOToMbJ')
spec=importlib.util.spec_from_file_location('shared_jetty48_each32_wqe8_retest_server',ROOT/'shared_jetty48_each32_wqe8_retest_server.py')
m=importlib.util.module_from_spec(spec);sys.modules[spec.name]=m;spec.loader.exec_module(m)
assert m.REVISION=='7efede6595227864d72e5464d1dcd641eb3855df'
assert m.EXPECTED=={1536:{8:576}} and m.FORWARDERS==48
# 只在旧主控、校时及 worker 均已消失后创建新的单档尝试，避免与遗留任务并行。
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdigit() or int(proc.name)==os.getpid():continue
 try:args=(proc/'cmdline').read_bytes().decode(errors='replace').split(chr(0))
 except (FileNotFoundError,ProcessLookupError,PermissionError):continue
 assert not any(str(ROOT) in a for a in args),'Old task process remains: '+proc.name

protected={os.getpid()}
cursor=os.getpid()
for depth in range(20):
 try:p=m.process_info(cursor)
 except (FileNotFoundError,ProcessLookupError):break
 protected.add(p['pid'])
 if p['parent']<=1:break
 cursor=p['parent']

def script_argument(args,cwd,extension):
 for arg in args[1:]:
  if not arg.endswith(extension) or arg.startswith('-'):continue
  path=pathlib.Path(arg)
  if not path.is_absolute():path=pathlib.Path(cwd)/path
  if path.resolve().is_relative_to(pathlib.Path(cwd).resolve()):return True
 return False

def noninteractive_parent(parent,origin):
 if parent['pid'] in protected or parent['cwd']!=origin['cwd']:return False
 name=pathlib.Path(parent['exe']).name
 if name in ('hydra_pmi_proxy','mpiexec.hydra','timeout'):return True
 if name.startswith('python'):
  return script_argument(parent['args'],parent['cwd'],'.py')
 if name in ('bash','sh'):
  if script_argument(parent['args'],parent['cwd'],'.sh'):return True
  # 同工作目录的明确非交互 shell 是当前占卡任务的祖先，排除交互 shell/SSH/服务。
  return any(flag in parent['args'] for flag in ('-c','-lc','-ec','-lec'))
 return False

def job_root(info):
 root=info;cursor=info
 for depth in range(8):
  if cursor['parent']<=1:break
  try:parent=m.process_info(cursor['parent'])
  except (FileNotFoundError,ProcessLookupError,PermissionError):break
  if not noninteractive_parent(parent,info):break
  root=parent;cursor=parent
 return root

# 保持 WQE8，仅将各目标发送量从16加到32 token，原样本及构建完整保留。
m.MATRIX=ROOT/'shared-jetty48-each32-wqe8-across-retest1-matrix'
MATRIX=m.MATRIX;MATRIX.mkdir(exist_ok=True)
audit=MATRIX/('cleanup-'+time.strftime('%Y%m%dT%H%M%S')+'.jsonl')

def record(value):
 with audit.open('a') as f:f.write(json.dumps(value)+'\n');f.flush();os.fsync(f.fileno())
 print(json.dumps(value),flush=True)

def ensure_idle(devices):
 for attempt in range(3):
  found=m.occupying_processes(devices)
  if not found:
   record(dict(stage='idle_confirmed',devices=devices,attempt=attempt,audit=str(audit)));return
  roots={r['pid']:r for r in (job_root(v) for v in found.values())}
  tree=dict(found);tree.update(roots);snapshot={}
  for proc in pathlib.Path('/proc').iterdir():
   if not proc.name.isdigit():continue
   try:snapshot[int(proc.name)]=m.process_info(int(proc.name))
   except (FileNotFoundError,ProcessLookupError,PermissionError):pass
  while True:
   children={pid:v for pid,v in snapshot.items() if v['parent'] in tree and pid not in tree}
   if not children:break
   tree.update(children)
  assert not (set(tree)&protected),'Cleanup would reach current SSH/test ancestors'
  assert all(pid>1 and pathlib.Path(v['exe']).name not in ['sshd','systemd'] for pid,v in tree.items())
  # 发信号之前持久化精确 PID/starttime/可执行文件，避免外部终止后只剩模糊心跳。
  record(dict(stage='cleanup_intent',devices=devices,attempt=attempt,occupants=[dict(pid=pid,exe=v['exe']) for pid,v in found.items()],roots=[dict(pid=pid,parent=v['parent'],start=v['start'],exe=v['exe'],cwd=v['cwd']) for pid,v in roots.items()],tree_count=len(tree)))
  for v in roots.values():m.matching_signal(v,signal.SIGTERM)
  for v in tree.values():m.matching_signal(v,signal.SIGTERM)
  time.sleep(3)
  for v in tree.values():m.matching_signal(v,signal.SIGKILL)
  time.sleep(2)
  record(dict(stage='cleanup_signals_complete',attempt=attempt,tree_count=len(tree)))
 remaining=m.occupying_processes(devices)
 assert not remaining,'Occupants restarted after bounded cleanup; stop'
 record(dict(stage='idle_confirmed',devices=devices,attempt=3,audit=str(audit)))

# 本进程校准前使用带审计的清理；子控制器在启动 worker 前仍执行原有占用检查。
m.ensure_idle=ensure_idle
# 同一套已通过的构建，额外固定 Host 哈希，避免误用另一提交的参数实现。
import hashlib
artifacts=json.loads((ROOT/'build-artifacts.json').read_text())
assert artifacts['ubx_ep16_first_hop']=='9fdd8afbb347c4595cf17d9ccfb12726e32081fa5125429c5e610c9ff1cda363'
assert all(hashlib.sha256((ROOT/'build'/name).read_bytes()).hexdigest()==digest for name,digest in artifacts.items())
m.main()
result_path=MATRIX/'same_zone_across_4p/wqe8/tokens1536/result.json'
v=json.loads(result_path.read_text())
assert v['revision']==m.REVISION and v['payload_verified'] and v['worker_exit_checked'] and v['queue_alias_verified']
assert v['tokens_per_jetty_per_peer']==32 and v['tokens_per_wqe']==8 and v['wqes_per_jetty']==12
assert v['wqe_token_histogram_per_rank']=={'8':576} and v['total_send_bytes']==75497472
assert v['jettys_created_per_rank']==48 and v['targets_per_jetty']==3 and v['shared_jetty']
assert v['warmup']==10 and v['measured']==50 and v['metric']=='doorbell_to_tail_cqe_poll'
print(json.dumps(dict(requested_case_passed=True,reused_verified_build=True,artifact_sha256=artifacts,revision=m.REVISION,workspace=str(ROOT),private_runtime=json.loads((ROOT/'private-runtime.json').read_text()),cases=[v])),flush=True)
