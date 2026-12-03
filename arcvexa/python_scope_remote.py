"""只读对比继承路径与解释器隔离检查，并确认源码同步前没有活跃项目进程。"""
import json
import os
from pathlib import Path
import subprocess
import sys


def main():
    root=Path('/home/c00996840/ai/ArcVexa')
    assert os.geteuid()==0
    revision=(root/'REVISION').read_text().strip()
    assert revision in ('7c19daf1cc1719ca898e1dc11a54f6450142b35c','d33dba9f6536ad3e3fe328117e75f0dd01d67d3d')
    shared=json.loads((root/'.arcvexa/conda.json').read_text())
    prefix=Path(shared['prefix'])
    assert shared['name']=='arc-vexa' and prefix==Path('/root/miniconda3/envs/arc-vexa')
    active=[]
    for path in Path('/proc').iterdir():
        if not path.name.isdigit() or path.name==str(os.getpid()):
            continue
        try:
            args=path.joinpath('cmdline').read_bytes().decode(errors='replace').split('\0')
            if any(str(root) in arg or str(prefix) in arg for arg in args):
                active.append(int(path.name))
        except OSError:
            pass
    report=dict(commit=revision,read_only=True,npu_tests_run=False,active_project_pids=active)
    assert not active,'project_processes_active_before_source_update'
    python=prefix/'bin/python'
    log_path=root/'run/scripts/green-python-scope.log'
    with log_path.open('wb') as log:
        for label,flags in (('inherited',[]),('isolated',['-I'])):
            checked=subprocess.run([str(python),*flags,'-B','-m','pip','check'],stdout=subprocess.PIPE,stderr=log,timeout=60)
            log.write(checked.stdout)
            report[label+'_check_exit']=checked.returncode
            report[label+'_issue_lines']=len(checked.stdout.splitlines()) if checked.returncode else 0
        probe="""import importlib.metadata as metadata,json
records=[]
for name in ('asc-op-compile-base','op-compile-tool','opc-tool','mindstudio-kpp','ms-service-profiler','schedule-search','cannsim'):
    try:
        distribution=metadata.distribution(name)
        records.append(dict(package=name,version=distribution.version,location=str(distribution.locate_file(''))))
    except metadata.PackageNotFoundError:
        pass
print(json.dumps(records))
"""
        locations=subprocess.run([str(python),'-B','-c',probe],stdout=subprocess.PIPE,stderr=log,timeout=30)
        assert locations.returncode==0,'metadata_location_probe_failed'
        report['tool_metadata']=json.loads(locations.stdout)
    assert report['isolated_check_exit']==0,'shared_environment_itself_has_broken_dependencies'
    report['status']='passed'
    print(json.dumps(report))


if __name__=='__main__':
    try:
        main()
    except Exception as exc:
        print(json.dumps(dict(status='failed',error_type=type(exc).__name__,
                              reason=str(exc) if isinstance(exc,AssertionError) else None,logs_saved_locally=True)),file=sys.stderr)
        raise SystemExit(1)
