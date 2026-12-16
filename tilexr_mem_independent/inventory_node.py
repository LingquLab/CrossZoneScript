"""Read bounded baseline candidates and device occupancy without NPU initialization."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

suffix=int(sys.argv[1])
def snapshot(device):
    p=subprocess.run([shutil.which('npu-smi') or '/usr/local/sbin/npu-smi','info','-t','proc-mem','-i',str(device)],
                     capture_output=True,text=True,timeout=10)
    pids=set(map(int,re.findall(r'Process id\s*:\s*(\d+)',p.stdout)))
    known=p.returncode==0 and bool(re.search(r'NPU ID\s*:\s*'+str(device)+r'(?:\s|$)',p.stdout))
    return dict(device=device,state=('busy' if pids else 'idle') if known else 'unknown')
with ThreadPoolExecutor(max_workers=8) as pool:devices=list(pool.map(snapshot,range(8)))
candidates=[];visited=0;deadline=time.monotonic()+18
roots=['/share/codex-950w','/dev/shm','/tmp','/workspace']
for base in roots:
    if time.monotonic()>deadline:break
    for directory,dirs,files in os.walk(base,followlinks=False):
        visited+=1
        dirs[:]=[d for d in dirs if d not in {'.git','site-packages','node_modules','weights','models','include','3rdparty'}]
        if directory.count(os.sep)-base.count(os.sep)>=5:dirs[:]=[]
        if visited>7000 or time.monotonic()>deadline:break
        for name in files:
            p=Path(directory)/name
            label=str(p).lower()
            if p.suffix.lower() not in {'.json','.log','.txt','.md'}:continue
            if not any(w in label for w in ('hccl','qualification','baseline')):continue
            try:
                if not p.is_file() or p.stat().st_size>2*1024*1024:continue
                text=p.read_text(errors='replace')[:65536]
            except OSError:continue
            if 'all_reduce_test' not in text and 'aiv_only' not in text:continue
            row=dict(path=str(p),bytes=p.stat().st_size,aiv_only='aiv_only' in text,
                     official_binary_named='all_reduce_test' in text,
                     mentions_target_pair=('7.248.102.57' in text and '7.248.102.58' in text),
                     has_rank_checks=bool(re.search(r'(rank.{0,30}(pass|correct)|error.{0,12}count)',text,re.I)))
            candidates.append(row)
            if len(candidates)>=24:break
        if len(candidates)>=24:break
    if len(candidates)>=24:break
binaries=[]
for base in ['/usr/local/Ascend','/workspace','/dev/shm','/tmp','/share/codex-950w']:
    if time.monotonic()>deadline:break
    for directory,dirs,files in os.walk(base,followlinks=False):
        dirs[:]=[d for d in dirs if d not in {'.git','site-packages','node_modules','weights','models','include','3rdparty'}]
        if directory.count(os.sep)-base.count(os.sep)>=5:dirs[:]=[]
        if time.monotonic()>deadline:break
        if 'all_reduce_test' in files:binaries.append(str(Path(directory)/'all_reduce_test'))
        if len(binaries)>=8:break
print(json.dumps(dict(host='7.248.102.'+str(suffix),read_only=True,npu_started=False,
    devices=devices,baseline_candidates=candidates,hccl_binaries=binaries,scan_directories=visited,
    baseline_qualification='RECORDS_REQUIRE_IDENTITY_CHECK' if candidates else 'NO_RECORD_FOUND_IN_BOUNDED_SEARCH')))
