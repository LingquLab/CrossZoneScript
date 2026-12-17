"""Read only approved migration paths and hardware status; never initialize NPUs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess as sp

ROOT=Path('/home/cyj/combine32-compare')
IMAGE=Path('/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/images/rootfs-verified32')
RUNTIME=Path('/home/cyj/verified32-sentinel')
RECIPE=ROOT/'pushonlyabba1217/ep16/recipe'


def file_info(path):
    if not path.is_file():return dict(exists=False)
    with path.open('rb') as source:digest=hashlib.file_digest(source,'sha256').hexdigest()
    return dict(exists=True,bytes=path.stat().st_size,sha256=digest)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--node',type=int,required=True)
    args=parser.parse_args()
    assert 57<=args.node<=68
    paths=(ROOT,ROOT/'install',ROOT/'pushonly1217-tokenmajor',
           ROOT/'sentinel-tokenmajor1216-ep16-work/TileXR/include/tilexr',RECIPE,RUNTIME,IMAGE)
    sizes=[]
    for path in paths:
        item=dict(path=str(path),exists=path.exists(),symlink=path.is_symlink())
        if path.exists():
            item['resolved']=str(path.resolve())
            if args.node==65:
                try:
                    result=sp.run(['du','-sx','-B1',str(path.resolve())],capture_output=True,text=True,timeout=45)
                    item['disk_bytes']=int(result.stdout.split()[0]) if result.returncode==0 else None
                except sp.TimeoutExpired:item['size_probe_timeout']=True
        sizes.append(item)
    statuses=[]
    for device in range(8):
        try:
            result=sp.run(['timeout','7s','npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=9)
            state=('idle' if result.returncode==0 and 'No process in device.' in result.stdout
                   and not re.search(r'Process id\s*:\s*\d+',result.stdout)
                   else 'busy' if result.returncode==0 else 'unknown')
            statuses.append(state)
        except (OSError,sp.TimeoutExpired):statuses.append('unknown')
    own=[]
    for entry in Path('/proc').iterdir():
        if not entry.name.isdigit() or int(entry.name)==os.getpid():continue
        try:
            argv=(entry/'cmdline').read_bytes().decode(errors='replace').split('\0')[:-1]
            scripts=[word for word in argv if word.startswith(str(RECIPE)+'/') and word.endswith('.py')]
            if scripts:own.append(dict(pid=int(entry.name),scripts=[Path(word).name for word in scripts]))
        except OSError:continue
    driver=Path('/usr/local/Ascend/driver/version.info')
    versions=[]
    if driver.is_file():
        versions=[line[:160] for line in driver.read_text(errors='replace').splitlines()
                  if re.match(r'^(Version|Innerversion|compatible_version)\s*=',line)][:4]
    static_paths=[]
    if args.node==65 and (RUNTIME/'run-image.sh').is_file():
        text=(RUNTIME/'run-image.sh').read_text()
        static_paths=sorted(set(re.findall(r'/(?:home|share|usr|etc|dev|opt)/[a-zA-Z0-9_./+-]+',text)))[:45]
    disk=shutil.disk_usage('/home/cyj' if Path('/home/cyj').exists() else '/home')
    result=dict(stage='POD3_MIGRATION_NODE_INVENTORY',node=args.node,architecture=platform.machine(),
        uid=os.getuid(),disk_free_bytes=disk.free,memory_available_bytes=next(
            int(line.split()[1])*1024 for line in Path('/proc/meminfo').read_text().splitlines()
            if line.startswith('MemAvailable:')),occupancy=statuses,paths=sizes,
        runtime=file_info(RUNTIME/'run-image.sh'),environment=file_info(RUNTIME/'env.sh'),
        benchmark=file_info(RECIPE/'abba_pushonly_bench.py'),
        native_manifest=file_info(ROOT/'pushonly1217-tokenmajor/ep32-build-source.json'),
        driver_version=versions,source_runtime_static_paths=static_paths,
        task_processes=own,tools={name:bool(shutil.which(name)) for name in ('rsync','tar','ssh','python3','npu-smi')},
        new_npu_tests=0,processes_stopped=0)
    print(json.dumps(result,separators=(',',':')),flush=True)


if __name__=='__main__':main()
