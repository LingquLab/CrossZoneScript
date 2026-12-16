"""Build the installed official HCCL Test with a private copy of host MPI, without NPU initialization."""
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile

root=Path('/dev/shm/tilexr-independent-mem-4abdd6b8-v1/qualification')
root.mkdir(exist_ok=False)
with tarfile.open(fileobj=io.BytesIO(sys.stdin.buffer.read()),mode='r:gz') as archive:
    archive.extractall(root/'mpi',filter='data')
sdk=Path('/usr/local/Ascend/ascend-toolkit/latest').resolve()
source=sdk/'tools/hccl_test'
assert source.is_dir() and (source/'Makefile').is_file()
shutil.copytree(source,root/'hccl_test',ignore=shutil.ignore_patterns('bin','build','.git','*.o'))
source_hashes={str(p.relative_to(source)):hashlib.sha256(p.read_bytes()).hexdigest()
               for p in source.rglob('*') if p.is_file() and p.suffix in ('.cc','.cpp','.h')}
command='''set -eu
source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
export LD_LIBRARY_PATH="$PWD/mpi/lib:$LD_LIBRARY_PATH"
make -C hccl_test -j8 HCCL_TEST_LOG_ENABLE MPI_HOME="$PWD/mpi" ASCEND_DIR="$ASCEND_HOME_PATH"
ldd hccl_test/bin/all_reduce_test > ldd-all-reduce.txt
ldd mpi/bin/hydra_pmi_proxy > ldd-hydra.txt
! grep 'not found' ldd-all-reduce.txt ldd-hydra.txt
'''
with (root/'build.log').open('x') as log:
    p=subprocess.run(['bash','-c',command],cwd=root,stdout=log,stderr=subprocess.STDOUT,timeout=300)
record=dict(npu_started=False,sdk=str(sdk),source=str(source),build_exit=p.returncode,
            status='PREPARED' if p.returncode==0 else 'BUILD_FAILED',root=str(root),source_sha256=source_hashes)
if p.returncode:
    record['errors']=[s[:300] for s in (root/'build.log').read_text(errors='replace').splitlines()
                      if any(w in s.lower() for w in ['error','failed','not found'])][-8:]
else:
    names=['hccl_test/bin/all_reduce_test','mpi/lib/libmpi.so','mpi/bin/hydra_pmi_proxy']
    record['binary_sha256']={n:hashlib.sha256((root/n).read_bytes()).hexdigest() for n in names}
    # Return bounded operational metadata rather than complete vendor source.
    texts=[p.read_text(errors='replace') for p in (root/'hccl_test/common/src').glob('*.cc')]
    text='\n'.join(texts)
    import re
    record['mpi_calls']=sorted(set(re.findall(r'\bMPI_[A-Za-z_0-9]+(?=\s*\()',text)))
    record['pmi_env_names']=sorted(set(re.findall(r'\b(?:PMI|OMPI|MV2)_[A-Z_0-9]+',text)))
    readme=(source/'README.md').read_text(errors='replace').splitlines()
    record['options']=[s[:240] for s in readme if re.search(r'\|\s*-(?:a|c|n|w|z|p|b|e)\s*\|',s)][:12]
    record['result_messages']=list(dict.fromkeys(re.findall(r'"([^"\n]{0,160}(?:[Cc]heck|[Cc]orrect|[Ww]rong|[Ss]uccess|[Ff]ail)[^"\n]{0,160})"',text)))[:12]
(root/'prepare.json').write_text(json.dumps(record,indent=2))
export={k:v for k,v in record.items() if k!='source_sha256'}
export['source_files']=len(source_hashes)
export['source_manifest_sha256']=hashlib.sha256(json.dumps(source_hashes,sort_keys=True).encode()).hexdigest()
print(json.dumps(export))
if p.returncode:raise SystemExit(1)
