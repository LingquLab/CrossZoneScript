# Copyright (c) 2026 TileXR Project.
# 有界查找实验机既有 MPI、RootInfo、拓扑和资格记录，只返回路径与格式元数据。
import json
import os
from pathlib import Path
import subprocess

roots = [Path('/etc'), Path('/usr/local'), Path('/opt'), Path('/root')]
hits = []
for directory in roots:
    if not directory.is_dir():
        continue
    count = 0
    for base, dirs, files in os.walk(directory):
        depth = len(Path(base).relative_to(directory).parts)
        dirs[:] = [d for d in dirs if not d.startswith('.') and d not in
                   ('site-packages', 'node_modules', '__pycache__', 'include', 'objects',
                    'lib', 'lib64', 'dist-packages', 'plog', 'device', 'run')]
        if depth >= 5:
            dirs[:] = []
        for name in files:
            count += 1
            lower = name.lower()
            selected = name in ('mpirun', 'mpiexec', 'mpicxx') or (
                ('rootinfo' in lower or 'root_info' in lower or 'topo' in lower) and lower.endswith('.json')) or (
                ('hccl' in lower or 'qualification' in lower) and lower.endswith(('.log', '.md', '.json')))
            if selected and len(hits) < 70:
                path = Path(base)/name
                hits.append(dict(path=str(path), bytes=path.stat().st_size))
        if count >= 20000:
            break
print(json.dumps(dict(stage='lab_existing_configuration', hostname=os.uname().nodename,
                      matching_files=hits, search_depth=5, per_root_file_limit=20000)))
binary=Path('/usr/local/Ascend/ascend-toolkit/latest/tools/hccl_test/bin/alltoall_test')
if binary.is_file():
    result=subprocess.run(['ldd',str(binary)],capture_output=True,text=True,timeout=10)
    print(json.dumps(dict(stage='hccl_dependencies', relevant=[line.strip() for line in result.stdout.splitlines()
          if any(t in line.lower() for t in ('mpi','hccl','ascend_hal','not found'))][:12])))

# 核对既有 benchmark 中引用的配置路径，不回传源文件或地址内容。
import re
references=[]
for directory in (Path('/root/ub-union-benchmark-9a110b34'),Path('/root/ubx-ep16-urma-79-topology')):
    if not directory.is_dir():
        continue
    scanned=0
    for base,dirs,files in os.walk(directory):
        dirs[:]=[d for d in dirs if not d.startswith('.') and d not in ('build','data','logs','log','__pycache__')]
        if len(Path(base).relative_to(directory).parts)>=4: dirs[:]=[]
        for name in files:
            scanned+=1
            path=Path(base)/name
            if path.suffix not in ('.sh','.py','.md','.json') or path.stat().st_size>262144: continue
            text=path.read_text(errors='replace')
            targets=sorted(set(re.findall(r'/(?:etc|root)/[A-Za-z0-9_./-]*(?:rootinfo|root_info)[A-Za-z0-9_./-]*[.]json',text,re.I)))
            if targets and len(references)<15: references.append(dict(file=str(path),referenced_paths=targets))
        if scanned>1000: break
print(json.dumps(dict(stage='lab_rootinfo_references',references=references)))
