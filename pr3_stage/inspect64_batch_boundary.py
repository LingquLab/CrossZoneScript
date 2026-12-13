"""只读核查64p外部批次外层驱动边界；不以空闲放行、不运行设备工作负载。"""
import argparse
import json
from pathlib import Path
import sys


REMOTE=r'''
import datetime,hashlib,json,os,re
from pathlib import Path
JOB='/share/deepep-test-r207-fydzY3or'
PROJECT=JOB+'/workspace/DeepEP-Flash-BC-1213-1211'
excluded={os.getpid()};parent=os.getppid()
for _ in range(8):
 excluded.add(parent)
 try:parent=int((Path('/proc')/str(parent)/'stat').read_text().rsplit(')',1)[1].split()[1])
 except (OSError,ValueError,IndexError):break
 if parent<=1:break
rows=[];views=[];uncertain=False
for p in Path('/proc').iterdir():
 if not p.name.isdigit() or int(p.name) in excluded:continue
 try:
  argv=(p/'cmdline').read_bytes().decode(errors='replace').split('\0');text=' '.join(argv)
  cwd=os.readlink(p/'cwd');stat=(p/'stat').read_text().rsplit(')',1)[1].split()
  if stat[0]=='Z' or not (PROJECT in text or cwd.startswith(PROJECT)):continue
  row=dict(pid=int(p.name),parent_pid=int(stat[1]),state=stat[0],executable=Path(argv[0]).name,
   argv_mentions_autotest='autotest.py' in text,argv_mentions_autoram='autoram.sh' in text,
   inline_while=bool(re.search(r'\bwhile\b',text)),inline_for=bool(re.search(r'\bfor\b',text)),
   sleep_seconds=re.findall(r'\bsleep\s+([0-9]+(?:\.[0-9]+)?)',text)[:4],
   script_names=[Path(a).name for a in argv if re.fullmatch(r'[A-Za-z0-9_./-]+\.(py|sh)',a)][:6],
   stdout_in_project=False)
  try:
   fd=os.readlink(p/'fd/1');row['stdout_in_project']=fd.startswith(PROJECT)
   if row['stdout_in_project']:row['stdout_basename']=Path(fd).name
  except OSError:pass
  rows.append(row)
  view=p/'root'
  if (view/PROJECT.lstrip('/')/'autoram.sh').is_file():views.append(view)
 except PermissionError:uncertain=True
 except (OSError,ValueError,IndexError):pass
known=[]
for pid in (2452894,2834760,2927921,2928672,2945265):
 p=Path('/proc')/str(pid);known.append(dict(pid=pid,exists=p.exists(),matches_project=any(r['pid']==pid for r in rows)))
source=[];markers=[]
if views:
 root=views[0]/PROJECT.lstrip('/')
 for name in ('autoram.sh','build5.sh','batch.sh','autotest.py'):
  path=root/name
  if not path.is_file() or path.stat().st_size>524288:continue
  raw=path.read_bytes();text=raw.decode(errors='replace');lines=text.splitlines()
  source.append(dict(name=name,sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw),
   control_lines=[dict(line=i+1,while_loop=bool(re.search(r'\bwhile\b',s)),for_loop=bool(re.search(r'\bfor\b',s)),
    launches_autotest='autotest.py' in s,launches_autoram='autoram.sh' in s,
    sleep_seconds=re.findall(r'\bsleep\s+([0-9]+(?:\.[0-9]+)?)',s),
    completion_marker=bool(re.search(r'(?i)batch.{0,20}(?:done|finish|complete)|(?:done|finish|complete).{0,20}batch',s)))
    for i,s in enumerate(lines) if re.search(r'\bwhile\b|\bfor\b|autotest\.py|autoram\.sh|\bsleep\b|(?i:batch.{0,20}(?:done|finish|complete))',s)][:30]))
 # 仅检查同一项目根目录的明确终态文件名，避免按字母截断遗漏。
 candidates=[]
 for i,p in enumerate(root.iterdir()):
  if i>=2000:break
  if p.is_symlink() or not p.is_file():continue
  if re.search(r'(?i)(batch|autoram|autotest).*(status|summary|done|finish|complete)|(status|summary|done|finish|complete).*(batch|autoram|autotest)',p.name):candidates.append(p)
 for p in sorted(candidates,key=lambda p:p.stat().st_mtime,reverse=True)[:12]:
  item=dict(name=p.name,bytes=p.stat().st_size,mtime_utc=datetime.datetime.fromtimestamp(p.stat().st_mtime,datetime.timezone.utc).isoformat())
  if p.suffix=='.json' and p.stat().st_size<262144:
   try:
    data=json.loads(p.read_text());item['fields']={k:v for k,v in data.items() if k in ('status','state','stage','completed','remaining','finished','exit_code','done') and isinstance(v,(int,float,bool,type(None))) or k in ('status','state','stage') and isinstance(v,str) and re.fullmatch('[A-Za-z0-9_ -]{1,60}',v)}
   except (ValueError,AttributeError):pass
  markers.append(item)
print(json.dumps(dict(status='PASS',purpose='read-only outer batch driver evidence; not batch completion or workload PASS',
 observed_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),npu_workloads_started=False,resume_gate_open=False,
 batch_terminal_confirmed=False,process_scan_uncertain=uncertain,project_processes=rows[:24],known_processes=known,
 live_driver_command_seen=any(r['argv_mentions_autotest'] or r['argv_mentions_autoram'] for r in rows),
 project_source_structure=source,terminal_marker_candidates=markers)),flush=True)
'''


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--args-file',type=Path,required=True,help='显式空JSON；固定57主机、已观察外部项目及外层PID，仅读/proc命令结构标记、父子关系和批次脚本循环/终态文件结构，不导出完整命令或源码、不启动NPU、不终止外部进程、不放行64p。')
    args=p.parse_args();assert json.loads(args.args_file.read_text(encoding='utf-8'))=={}
    output=args.args_file.resolve().parent;runs=Path.cwd()/'runs';compile(REMOTE,'batch-boundary-readonly','exec')
    sys.path.insert(0,str(runs/'pr3-verified32-standalone-image-backup-20261212/1/execution/source/deepgemm_green64'))
    from direct_ssh import DirectSSH
    from session_ssh import HELPER
    from deploy_four_direct import remote_script
    with DirectSSH(output/'read-only-logs',HELPER) as ssh:report=ssh.run('7.248.102.57',remote_script(REMOTE,''),'outer-boundary',timeout=90)
    assert report.get('status')=='PASS',report
    (output/'batch-boundary-evidence.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report),flush=True)


if __name__=='__main__':main()
