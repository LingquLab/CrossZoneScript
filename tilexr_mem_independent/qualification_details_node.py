"""Read installed HCCL Test build requirements and MPI locations; execute no accelerator code."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

container=sys.argv[1]
assert container in {'deepep_test','deepep_test_zzy','megamoepod-4abdd6b8-transport-v1'}
def mpi_paths():
    patterns=['/usr/local/*/bin/mpirun','/usr/local/*/bin/mpicxx','/opt/*/bin/mpirun',
              '/opt/*/bin/mpicxx','/usr/bin/mpirun*','/usr/lib/*/openmpi/bin/mpirun',
              '/usr/local/*/lib/libmpi.so*','/usr/lib/*/libmpi.so*','/usr/local/*/include/mpi.h']
    return sorted({str(p) for pattern in patterns for p in Path('/').glob(pattern.lstrip('/')) if p.is_file()})[:30]
row=dict(read_only=True,npu_started=False,host_mpi=mpi_paths())
probe='''import hashlib,json,re,shutil
from pathlib import Path
row=dict(sdk=str(Path('/usr/local/Ascend/ascend-toolkit/latest').resolve()))
patterns=['usr/local/*/bin/mpirun','usr/local/*/bin/mpicxx','opt/*/bin/mpirun','opt/*/bin/mpicxx',
 'usr/bin/mpirun*','usr/lib/*/openmpi/bin/mpirun','usr/local/*/lib/libmpi.so*','usr/lib/*/libmpi.so*','usr/local/*/include/mpi.h']
row['mpi']=sorted({str(p) for pattern in patterns for p in Path('/').glob(pattern) if p.is_file()})[:30]
root=Path('/usr/local/Ascend/ascend-toolkit/latest/tools/hccl_test')
row['tool_root']=str(root.resolve())
row['build_files']={}
for name in ['CMakeLists.txt','Makefile']:
 p=root/name
 if not p.is_file():continue
 text=p.read_text(errors='replace')
 row['build_files'][name]=dict(sha256=hashlib.sha256(p.read_bytes()).hexdigest(),
  variables=sorted(set(re.findall(r'(?:\\$\\{|\\$\\(|-D)([A-Z][A-Z_0-9]+)',text))),
  mpi_required='MPI' in text or 'mpic' in text,
  cmake_targets=re.findall(r'add_executable\\s*\\(\\s*([^\\s\\)]+)',text))
row['source_files']=[str(p.relative_to(root)) for p in root.rglob('*') if p.is_file() and p.suffix in ('.cc','.cpp','.h','.sh')][:50]
row['documentation']=[]
p=root/'README.md'
if p.is_file():
 text=p.read_text(errors='replace')
 lines=text.splitlines()
 for i,line in enumerate(lines):
  if any(word in line for word in ['aiv_only','-a |','MPI_HOME','MPI_INSTALL_PATH','HCCL_TEST','MPI_PATH','make MPI','cmake -D','mpirun -f']):
   row['documentation'].append(dict(line=i+1,text=line[:260]))
row['documentation']=row['documentation'][:12]
print(json.dumps(row))
'''
p=subprocess.run(['docker','exec','-i',container,'python3','-'],input=probe,capture_output=True,text=True,timeout=35)
row['container_read_exit']=p.returncode
if p.returncode==0:row['container']=json.loads(p.stdout)
print(json.dumps(row))
