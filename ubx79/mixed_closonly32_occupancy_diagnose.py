"""只读核对清理后仍占卡的进程身份、父链及已发送信号，不启动性能测试。"""
import json,pathlib,shlex,subprocess,sys
from shared_jetty48_abcabc_wqe16_run import SSH,STAGE
REMOTE=r'''
import json,pathlib,subprocess,re,time,os
root=pathlib.Path('/root/ubx79-mixed-closonly32-eca4346-xSUMrwKL')
assert json.loads((root/'deployment.json').read_text())['revision']=='eca4346426b952fbdb55d674864ee7162b1d56d2'
def info(pid):
 p=pathlib.Path('/proc',str(pid))
 try:
  words=p.joinpath('stat').read_text().rsplit(')',1)[1].split()
  args=p.joinpath('cmdline').read_bytes().decode(errors='replace').split(chr(0))
  status=p.joinpath('status').read_text().splitlines()
  return dict(pid=pid,parent=int(words[1]),state=words[0],start=words[19],
    exe=str(p.joinpath('exe').readlink()),cwd=str(p.joinpath('cwd').readlink()),
    scripts=[a for a in args[1:] if a.endswith(('.py','.sh')) and not any(c.isspace() for c in a)][:4],
    wchan=p.joinpath('wchan').read_text().strip(),
    pending_signals=[s for s in status if s.startswith(('SigPnd:','ShdPnd:'))])
 except (OSError,ValueError):return dict(pid=pid,unavailable=True)
def snapshot():
 result={}
 for dev in range(16):
  r=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(dev)],capture_output=True,text=True,timeout=8)
  ids=[int(x) for x in re.findall(r'Process id\s*:\s*(\d+)',r.stdout)]
  assert r.returncode==0 and (ids or 'No process in device' in r.stdout)
  if ids:result[str(dev)]=ids
 return result
first=snapshot()
audit=root/'occupant-cleanup.jsonl'
records=[json.loads(v) for v in audit.read_text().splitlines()] if audit.exists() else []
last=records[-48:]
chains=[];details={}
all_pids=sorted({p for row in first.values() for p in row})
for pid in all_pids[:16]:
 chain=[];visited=set();cur=pid
 for _ in range(8):
  if cur<=1 or cur in visited:break
  visited.add(cur);v=info(cur);details[cur]=v;chain.append(cur)
  if v.get('unavailable'):break
  if pathlib.Path(v['exe']).name in ('sshd','systemd','init'):break
  cur=v['parent']
 chains.append(chain)
second=snapshot()
result=dict(read_only=True,workspace=str(root),revision='eca4346426b952fbdb55d674864ee7162b1d56d2',
 occupancy_before=first,occupancy_after=second,occupant_ancestry=chains,process_details=list(details.values()),
 occupant_detail_limit=16,occupant_details_omitted=max(0,len(all_pids)-16),
 cleanup_signal_record_count=len(records),cleanup_recent=last,
 killed_processes_still_present=[info(pid) for pid in sorted({v['pid'] for v in last}) if pathlib.Path('/proc',str(pid)).exists()],
 attempts=[dict(attempt=p.name,receipt=json.loads((p/'receipt.json').read_text()) if (p/'receipt.json').exists() else None)
  for p in root.glob('clos-only32-attempt-*')],
 verified_result_exists=(root/'verified-result.json').exists())
body=json.dumps(result)
assert len(body.encode())<24000,'Bounded occupancy evidence too large'
print(body)
'''
def main():
    p=subprocess.run(SSH+['root@90.90.93.79','python3 -c '+shlex.quote(REMOTE)],capture_output=True,timeout=320)
    (STAGE/'mixed-closonly32-occupancy-diagnose.log').write_bytes(p.stdout+p.stderr)
    if p.returncode:
        sys.stderr.write(p.stderr[-2000:].decode(errors='replace'));raise SystemExit(p.returncode)
    result=json.loads(p.stdout)
    assert result['read_only'] and result['workspace'].endswith('eca4346-xSUMrwKL')
    print(json.dumps(result))
if __name__=='__main__':main()
