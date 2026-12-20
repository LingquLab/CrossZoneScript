"""Prepare the authorized .61/.62 pair and inventory .63 cleanup candidates."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import sys
import combine_6364_trace_prepare as prepare
import combine_ep16_correctness as runner

SCAN=r'''from pathlib import Path
import heapq,json,os,shutil,stat,time
root=Path('/home/cyj')
started=time.monotonic()
stack=[root]
largest=[]
directories={}
seen=set()
count=0
partial=False
while stack:
    if time.monotonic()-started>35 or count>400000:
        partial=True;break
    directory=stack.pop()
    try:
        entries=list(os.scandir(directory))
    except OSError:
        continue
    for entry in entries:
        try:
            if entry.is_symlink():continue
            path=Path(entry.path)
            if entry.is_dir(follow_symlinks=False):
                if entry.name not in ['.ssh','.gnupg']:
                    stack.append(path)
                continue
            info=entry.stat(follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode):continue
            count+=1
            identity=(info.st_dev,info.st_ino)
            if identity in seen:continue
            seen.add(identity)
            allocated=info.st_blocks*512
            relative=path.relative_to(root)
            top=relative.parts[0]
            directories[top]=directories.get(top,0)+allocated
            if allocated<64*1024**2:continue
            kind='unclassified'
            if top.startswith(('DeepGEMM-Ascend-combine-','combine-6364-','combine-63-')):
                kind='current_task_artifact'
            if entry.name.startswith('core'):
                with path.open('rb') as source:
                    header=source.read(20)
                if header[:4]==b'\x7fELF' and len(header)>=18:
                    endian='little' if header[5]==1 else 'big'
                    if int.from_bytes(header[16:18],endian)==4:kind='ELF_core_dump'
            if '.cache/pip' in relative.as_posix():kind='pip_download_cache'
            record={'path':str(path),'bytes':info.st_size,'allocated_bytes':allocated,
                    'age_hours':round((time.time()-info.st_mtime)/3600,1),'kind':kind,
                    'dev':info.st_dev,'ino':info.st_ino,'mtime_ns':info.st_mtime_ns}
            item=(allocated,str(path),record)
            if len(largest)<24:heapq.heappush(largest,item)
            elif item[:2]>largest[0][:2]:heapq.heapreplace(largest,item)
        except OSError:
            continue
disk=shutil.disk_usage(root)
result={'host':'7.248.102.63','root':str(root),'free_bytes':disk.free,'files_scanned':count,'partial':partial,
        'largest':[item[2] for item in sorted(largest,reverse=True)],
        'directory_allocated_bytes':sorted(directories.items(),key=lambda item:item[1],reverse=True)[:16],
        'mutated':False}
(root/'combine-storage-inventory-20261220.json').write_text(json.dumps(result,indent=2))
print('CZD_STORAGE_INVENTORY '+json.dumps(result,sort_keys=True))
'''

def preparation():
    prepare.HOSTS=('7.248.102.61','7.248.102.62')
    code=prepare.main()
    path=Path('combine-6364-trace-prepared.json')
    if path.is_file():
        Path('combine-6162-trace-prepared.json').write_bytes(path.read_bytes())
    return code

with ThreadPoolExecutor(max_workers=2) as pool:
    build_future=pool.submit(preparation)
    scan_future=pool.submit(runner.remote_program,'7.248.102.63',SCAN,'CZD_STORAGE_INVENTORY ',65)
    inventory=scan_future.result()
    Path('combine-63-storage-inventory.json').write_text(json.dumps(inventory,indent=2),encoding='utf-8')
    print(json.dumps({'inventory':inventory},sort_keys=True))
    status=build_future.result()
sys.exit(status)
