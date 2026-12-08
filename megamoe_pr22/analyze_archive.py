"""只读分析用户指定的绿区性能归档；不提取或执行归档代码。"""
import json
from pathlib import Path, PurePosixPath

from common import HOSTS, folder, options, remote

ARCHIVE = '/mnt/share/t00953803/EP64-pr22-pr23-ahxv9Ney/pr22-timer1.tar.gz'


def main():
    args = options()
    assert set(args) <= {'action', 'timer'} and args.get('action') == 'inventory'
    assert type(args.get('timer', 1)) is int and args.get('timer', 1) in (0, 1)
    target = str(PurePosixPath(ARCHIVE).with_name('pr22-timer0.tar.gz')) if args.get('timer', 1) == 0 else ARCHIVE
    saved = folder('archive-inventory')
    code = r'''import csv,datetime,io,json,tarfile
from pathlib import Path
path=Path(ARCHIVE)
result=dict(status='failed',archive=ARCHIVE,read_only=True,npu_workloads_started=False)
try:
    assert path.is_file(),'archive_not_found'
    stat=path.stat()
    result.update(archive_bytes=stat.st_size,modified_utc=datetime.datetime.fromtimestamp(stat.st_mtime,datetime.timezone.utc).isoformat())
    members=[]
    samples=[]
    declared=0
    fields={'timer','clock','clock_align','clock_lead_us','clock_align_lead_us','measure_timer','num_tokens','num_processes','routing','hosts','port','repo','python','world_size','revision','commit','git_commit','branch','iterations','samples_per_rank','warmups','backend','scope','low_latency','combine_policy'}
    with path.open('rb') as raw:
        with tarfile.open(fileobj=raw,mode='r|gz') as archive:
            for member in archive:
                members.append(dict(name=member.name,bytes=member.size,regular=member.isfile()))
                declared+=member.size
                name=Path(member.name).name
                if member.isfile() and member.size<=2*1024*1024:
                    if name in ('config.json','receipt.json','kernel_distributions.json','timer_summary.json','code_sync.json'):
                        content=json.load(archive.extractfile(member))
                        sample=dict(name=member.name,json_type=type(content).__name__)
                        if isinstance(content,dict):
                            sample['keys']=list(content)[:50]
                            sample['metadata']={key:content[key] for key in fields if key in content}
                        elif isinstance(content,list):
                            sample['items']=len(content)
                            if content and isinstance(content[0],dict): sample['item_keys']=list(content[0])[:50]
                        samples.append(sample)
                    elif name.endswith('.csv') and len(samples)<8:
                        handle=io.StringIO(archive.extractfile(member).read().decode('utf-8-sig',errors='replace'),newline='')
                        header=next(csv.reader(handle),[])
                        samples.append(dict(name=member.name,csv_header=header[:60]))
                if len(members)>=40 or declared>=512*1024*1024 or raw.tell()>=32*1024*1024:
                    result['listing_partial']=True
                    break
            else: result['listing_partial']=False
        result['compressed_bytes_read']=raw.tell()
    result.update(status='passed',first_members=members,recognized_metadata=samples)
except Exception as exc:
    result['error_type']=type(exc).__name__
    result['reason']=str(exc)[:180] if isinstance(exc,AssertionError) else 'archive_inventory_failed'
print(json.dumps(result))
'''
    report = remote(HOSTS[0], 'ARCHIVE=' + repr(target) + '\n' + code, saved, 150)
    report['saved_report'] = str(saved / 'result.json')
    (saved / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))
    if report.get('status') != 'passed': raise SystemExit(1)


if __name__ == '__main__':
    main()
