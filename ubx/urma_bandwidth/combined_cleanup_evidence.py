"""Read three failed combined-test cleanup journals and current resource-holder ancestry; never signal or launch NPU work."""
import argparse,ast,hashlib,json,os,shlex,shutil,subprocess
from pathlib import Path
REVISION='c43c9b79f56d124bc9d1c9e8e33123f480d22df1'
REMOTE=r'''
import ast,hashlib,json,os,sys
from pathlib import Path
root=Path('/root/ubx-ep16-urma-c43c9b79f56d')
assert (root/'build-revision').read_text().strip()=='c43c9b79f56d124bc9d1c9e8e33123f480d22df1'
source=(root/'benchmark-release-devices.py').read_bytes()
assert hashlib.sha256(source).hexdigest()==sys.argv[1]
tree=ast.parse(source)
selected=[node for node in tree.body if isinstance(node,(ast.Import,ast.ImportFrom,ast.FunctionDef))]
namespace={'NICS':{'hrn5_'+str(i) for i in range(8)}}
exec(compile(ast.Module(body=selected,type_ignores=[]),'resource-readonly-definitions','exec'),namespace)
compact=namespace['compact'];snapshot=namespace['snapshot'];identity=namespace['identity']
records=[];old_pids=set()
for index in range(1,4):
    journal=Path('/root')/('urma-send-c43c9b79f56d-before-calibration-b22-combined1-c'+str(index)+'.json')
    row=json.loads(journal.read_bytes())
    entry={key:row.get(key) for key in ('phase','ready','error')}
    entry.update(check=index,signal_count=len(row.get('signals',[])))
    for stage in ('before','after'):
        if stage in row:
            view=compact(row[stage]);old_pids.update(int(p) for p in row[stage]['processes'])
            view['processes']=view['processes'][:12];entry[stage]=view
    records.append(entry)
current=snapshot();view=compact(current);assert len(current['processes'])<=64
wanted=set(current['processes']);old_live=[identity(pid) for pid in sorted(old_pids)]
wanted.update(p['pid'] for p in old_live if p is not None)
ancestry=[];seen=set()
for initial in sorted(wanted):
    pid=initial
    for depth in range(5):
        if pid<=1 or pid in seen:break
        seen.add(pid);info=identity(pid)
        if info is None:break
        directory=Path('/proc')/str(pid)
        try:
            args=(directory/'cmdline').read_bytes().split(b'\0')
            scripts=sorted({Path(a.decode(errors='replace')).name for a in args if a.endswith((b'.py',b'.sh'))})[:4]
            cwd=Path(os.readlink(directory/'cwd')).name
        except FileNotFoundError:scripts=[];cwd=None
        ancestry.append({key:info[key] for key in ('pid','name','start_ticks','ppid')}|dict(executable_basename=Path(info['executable']).name,script_basenames=scripts,cwd_basename=cwd))
        pid=info['ppid']
        if len(ancestry)>=40:break
    if len(ancestry)>=40:break
case=root/'bs512-urma-send-combined-1us-2a342af-1'
output=dict(read_only=True,signals_sent=0,npu_work_launched=False,revision='c43c9b79f56d124bc9d1c9e8e33123f480d22df1',build_status=(root/'build-status.txt').read_text().strip(),case_exists=case.exists(),cleanup_records=records,current=view,ancestry=ancestry)
text=json.dumps(output,separators=(',',':'),ensure_ascii=True);assert len(text.encode())<11000
print(text)
'''

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    assert json.loads(parser.parse_args().args_file.read_text())==dict(host='root@90.90.93.79',revision=REVISION)
    ast.parse(REMOTE)
    digest=hashlib.sha256(Path(__file__).with_name('release_devices79_compatible.py').read_bytes()).hexdigest()
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh');assert ssh
    command=shlex.join(['python3','-I','-',digest])
    run=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=8','-o','StrictHostKeyChecking=yes','root@90.90.93.79',command],input=REMOTE.encode(),capture_output=True,timeout=100)
    Path('combined-cleanup-evidence.stdout.log').write_bytes(run.stdout)
    Path('combined-cleanup-evidence.stderr.log').write_bytes(run.stderr)
    assert run.returncode==0,'read-only cleanup evidence failed; inspect saved logs'
    row=json.loads(run.stdout);assert row['read_only'] and row['signals_sent']==0
    print(json.dumps(row,separators=(',',':')))

if __name__=='__main__':main()
