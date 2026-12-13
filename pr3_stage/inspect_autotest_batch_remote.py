"""只读核对指定autotest批次的进程与可能的批次收尾证据。"""
import ast
import datetime
import json
import os
from pathlib import Path
import re
import types

JOB = '/share/deepep-test-r207-fydzY3or'
PROJECT = JOB + '/workspace/DeepEP-Flash-BC-1213-1211'


def safe(value, limit=240):
    value=str(value)
    if re.search(r'(?i)bearer|password|secret|api[_-]?key|access[_-]?token|sk-[a-z0-9]{12}',value):
        return '[redacted]'
    return ''.join(c for c in value if c.isprintable())[:limit]


def main():
    resources=types.ModuleType('resources')
    exec(compile(RESOURCE_CODE,'resource-probe','exec'),resources.__dict__)
    snapshot=resources.snapshot()
    matches=[];uncertain=False;roots=[]
    for proc in Path('/proc').iterdir():
        if not proc.name.isdigit() or int(proc.name)==os.getpid():continue
        try:
            argv=(proc/'cmdline').read_bytes().decode(errors='replace').split('\0')
            cwd=os.readlink(proc/'cwd')
            if not (JOB in ' '.join(argv) or cwd.startswith(JOB)):
                continue
            stat=(proc/'stat').read_text().rsplit(')',1)[1].split()
            if stat[0]=='Z':continue
            paths=[safe(x) for x in argv if re.fullmatch(r'[A-Za-z0-9_./:@+\\-]+\.(?:py|sh|json|log)',x)]
            matches.append(dict(pid=int(proc.name),parent_pid=int(stat[1]),state=stat[0],
                executable=safe(Path(argv[0]).name),cwd=safe(cwd),script_paths=paths[:4]))
            root=proc/'root'
            if (root/PROJECT.lstrip('/')).is_dir():roots.append(root)
        except PermissionError:uncertain=True
        except (OSError,ValueError,IndexError):pass
    report=dict(host=HOST,status='queried',observed_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        read_only=True,npu_workloads_started=False,all_idle=snapshot['all_idle'],
        busy_devices=sum(bool(c['pids']) for c in snapshot['cards']),
        device_query_uncertain=any(c['query_rc']!=0 for c in snapshot['cards']),
        matching_process_count=len(matches),matching_processes=matches[:14],process_scan_uncertain=uncertain,
        batch_terminal_confirmed=False)
    if HOST.endswith('.57'):
        # 限定本批次的目录；不用其他项目日志，不导出源码或任意JSON内容。
        view=roots[0] if roots else Path('/')
        job=view/JOB.lstrip('/');project=view/PROJECT.lstrip('/')
        report['job_root_visible']=job.is_dir()
        entries=[];candidates=[]
        for folder in (job,job/'results',job/'logs',project,project/'results',project/'logs'):
            if not folder.is_dir():continue
            for p in sorted(folder.iterdir())[:80]:
                if p.is_symlink():continue
                entries.append(dict(path=safe(str(p.relative_to(view))),is_directory=p.is_dir(),
                    bytes=p.stat().st_size,mtime_utc=datetime.datetime.fromtimestamp(p.stat().st_mtime,datetime.timezone.utc).isoformat()))
                if p.is_file() and p.suffix=='.json' and p.stat().st_size<=262144 and re.search(r'(?i)summary|status|result|manifest|queue|batch',p.name):
                    try:
                        data=json.loads(p.read_text())
                        if isinstance(data,dict):
                            allowed=('status','state','stage','total','completed','failed','pending','remaining','finished','done','exit_code','start_time','end_time','finished_at','completed_at')
                            fields={k:safe(v,160) if isinstance(v,str) else v for k,v in data.items() if k in allowed and isinstance(v,(str,int,float,bool,type(None)))}
                            candidates.append(dict(path=safe(str(p.relative_to(view))),fields=fields,keys=[safe(k,70) for k in list(data)[:16]]))
                    except (OSError,ValueError):pass
        report['directory_entries']=entries[:130]
        report['status_candidates']=candidates[:20]
        source=project/'autotest.py'
        if source.is_file() and source.stat().st_size<=524288:
            tree=ast.parse(source.read_text())
            loops=[n for n in ast.walk(tree) if isinstance(n,(ast.For,ast.While))]
            report['autotest_structure']=dict(bytes=source.stat().st_size,
                functions=[dict(name=n.name,line=n.lineno) for n in tree.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef))][:20],
                loops=[dict(type=type(n).__name__,line=n.lineno) for n in loops[:20]],
                limitation='AST结构不证明外部调度批次已结束；需核实整批终态，不以单case结束或短暂空闲代替')
        # 并行准备恢复64p：只读上次失败的完整栈帧，确认HCCL报告边界。
        failed=Path('/run/deepep-tilexr-pr3/out/ep64-native-urma-dispatch-full-mte-A1-eabf73e96f/worker.log')
        if failed.is_file() and failed.stat().st_size<=131072:
            lines=failed.read_text(errors='replace').splitlines()
            report['our_previous_failure_frames']=[safe(x.strip(),260) for x in lines if re.search(r'File [\"\x27].*, line \d+|[A-Za-z_]+Error:',x)][:18]
    assert len(json.dumps(report).encode())<35000
    print(json.dumps(report),flush=True)


if __name__=='__main__':main()
