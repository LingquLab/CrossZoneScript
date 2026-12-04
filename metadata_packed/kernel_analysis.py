"""Parse raw profiler kernel/task records without device work or timing sums."""
import csv
import hashlib
import json
import math
from pathlib import Path
import statistics

NAME_COLUMNS=('Kernel Name','KernelName','kernelName','Op Name','OP Type','Op Type')
START_COLUMNS=('Task Start Time(us)','Start Time(us)','Start Time')


def describe(values):
    ordered=sorted(values)
    p=(len(ordered)-1)*.95
    lo,hi=math.floor(p),math.ceil(p)
    mean=statistics.mean(values)
    sd=statistics.pstdev(values)
    return dict(count=len(values),mean=mean,median=statistics.median(values),min=min(values),max=max(values),
                p95=ordered[lo]+(ordered[hi]-ordered[lo])*(p-lo),stddev=sd,cv_percent=sd/mean*100 if mean else 0)


def parse_rank(directory):
    meta=json.loads((directory/'capture-metadata.json').read_text())
    assert meta['capture_calls']==30 and meta['retained_calls']==25
    details=[]
    files=[]
    for path in sorted(directory.rglob('op_summary*.csv')):
        groups={}
        exp_count=0
        with path.open(encoding='utf-8-sig',newline='') as stream:
            reader=csv.DictReader(stream)
            fields=set(reader.fieldnames or ())
            assert 'Task Duration(us)' in fields, (str(path),'missing duration')
            start_key=next((key for key in START_COLUMNS if key in fields),None)
            assert start_key, (str(path),'missing chronology')
            for row in reader:
                name=next((row[key] for key in NAME_COLUMNS if row.get(key)),'')
                searchable=' '.join(row.get(key,'') or '' for key in NAME_COLUMNS)
                if 'mega_moe' not in searchable.lower() and 'megamoe' not in searchable.lower():
                    continue
                duration=float(row['Task Duration(us)'])
                start=float(row[start_key])
                wait=float(row.get('Task Wait Time(us)') or 0)
                assert all(math.isfinite(v) and v>=0 for v in (duration,start,wait))
                key=(name,row.get('Task Type',''))
                groups.setdefault(key,[]).append((start,duration,wait))
        if not groups:
            continue
        digest=hashlib.sha256(path.read_bytes()).hexdigest()
        files.append(dict(path=str(path),sha256=digest))
        for (name,kind),values in groups.items():
            ordered=sorted(values)
            assert len(ordered)==30,(meta['rank'],name,kind,'expected30',len(ordered))
            kept=ordered[5:]
            duration=[value[1] for value in kept]
            wait=[value[2] for value in kept]
            gaps=[kept[i][0]-kept[i-1][0] for i in range(1,len(kept))]
            details.append(dict(kernel_name=name,task_type=kind,raw_count=30,discarded=5,
                durations_us=duration,waits_us=wait,start_times_us=[v[0] for v in kept],
                duration_us=describe(duration),wait_us=describe(wait),start_interval_us=describe(gaps),
                csv_sha256=digest))
    assert details,(meta['rank'],'No MegaMoE kernel records')
    assert len({(d['kernel_name'],d['task_type']) for d in details})==len(details),'Duplicate CSV capture'
    return dict(rank=meta['rank'],arm=meta['arm'],block=meta['block'],capture=meta,kernel_details=details,raw_files=files)
