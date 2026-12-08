"""Locate installed HCCL Test and retained qualification records without launching an NPU workload."""
import argparse
import json
from pathlib import Path
import shlex

from run import DEPS, TOOLKIT, ssh

REMOTE = r'''
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

base=Path('/root')
records=[]
paths=set()
for pattern in ('*hccl*','*HCCL*','*qualification*','ubx-*/*hccl*','ubx-*/*HCCL*',
                'ubx-*/*qualification*','ubx-hccl-qualification/*/record.json','ubx-*/*/*hccl*','ubx-*/*/*qualification*'):
    paths.update(base.glob(pattern))
for entry in sorted(paths)[:80]:
    if 'rootinfo' in entry.name or entry.name.endswith(('.py','.sh','.cpp','.h')):
        continue
    files=[entry] if entry.is_file() else [p for p in entry.iterdir() if p.is_file() and p.suffix in ('.log','.json','.md','.txt')]
    for path in sorted(files)[:8]:
        if len(records)>=24:
            break
        with path.open('rb') as stream:
            body=stream.read(12000)
        lines=body.decode(errors='replace').splitlines()
        chosen=[line.strip()[-200:] for line in lines if re.search(r'PASS|FAIL|HCCL|hccl|CANN|rank|device|950|firmware|driver',line)
                and not re.search(r'password|secret|api.key|access.key|authorization|token',line,re.I)]
        records.append(dict(path=str(path),bytes=path.stat().st_size,excerpts=chosen[-4:]))

roots=[Path(sys.argv[1]).parent,Path('/usr/local/Ascend/ascend-toolkit/latest'),Path('/root/hccl_test'),Path('/root/hccl-test')]
tools=set()
found=shutil.which('all_reduce_test')
if found:
    tools.add(Path(found).resolve())
for root in roots:
    for relative in ('bin/all_reduce_test','build/bin/all_reduce_test','hccl_test/bin/all_reduce_test',
                     'tools/hccl_test/bin/all_reduce_test','tools/hccl-test/bin/all_reduce_test'):
        path=root/relative
        if path.is_file():
            tools.add(path.resolve())
metadata={}
for path in (Path('/usr/local/Ascend/driver/version.info'),Path(sys.argv[1]).parent/'version.cfg'):
    if path.is_file():
        lines=[line[:180] for line in path.read_text(errors='replace').splitlines()
               if re.search(r'version|driver|firmware|runtime|cann',line,re.I)]
        metadata[str(path)]=lines[:12]
mpi_libraries=set()
for prefix in (Path('/usr/local'),Path('/opt'),Path('/usr/lib'),Path('/lib'),Path('/root')):
    for pattern in ('lib/libmpi.so.12','lib64/libmpi.so.12','*/libmpi.so.12',
                    '*/lib/libmpi.so.12','*/lib64/libmpi.so.12','*/*/lib/libmpi.so.12'):
        mpi_libraries.update(path.resolve() for path in prefix.glob(pattern) if path.is_file())
launchers={name:shutil.which(name) for name in ('mpirun','mpiexec')}
environment=os.environ.copy()
if mpi_libraries:
    directories=sorted({str(path.parent) for path in mpi_libraries})
    environment['LD_LIBRARY_PATH']=':'.join(directories+[environment.get('LD_LIBRARY_PATH','')])
help_rows=[]
for path in sorted(tools)[:2]:
    result=subprocess.run([str(path),'-h'],capture_output=True,text=True,timeout=15,env=environment)
    lines=[line[-220:] for line in (result.stdout+result.stderr).splitlines() if re.search(
        r'usage|Usage|aiv|accelerator|device|rank|group|\-g |\-a |\-b |\-e |\-n |\-c ',line)]
    missing=[]
    if result.returncode==127:
        loader=subprocess.run(['ldd',str(path)],capture_output=True,text=True,timeout=10,env=environment)
        missing=[line.strip()[:200] for line in loader.stdout.splitlines() if 'not found' in line]
    help_rows.append(dict(path=str(path.resolve()),exit=result.returncode,help=lines[:24],missing_libraries=missing))
print(json.dumps(dict(record_candidates=records,hccl_test=help_rows,mpi_libraries=sorted(map(str,mpi_libraries)),
                     mpi_launchers=launchers,metadata=metadata,workload_started=False),separators=(',',':')))
'''


def main():
    cli=argparse.ArgumentParser()
    cli.add_argument('--args-file',type=Path,required=True)
    json.loads(cli.parse_args().args_file.read_text())
    command='set -e; source '+shlex.quote(TOOLKIT)+' >/dev/null; exec python3 - '+shlex.quote(TOOLKIT)
    result=ssh(['bash','-lc',command], 'qualification-inventory.log',timeout=85,data=REMOTE.encode())
    assert result.returncode==0, 'qualification inventory SSH failed'
    report=json.loads(result.stdout)
    assert report['workload_started'] is False
    print(json.dumps(report,separators=(',',':')))


if __name__=='__main__':
    main()
