"""Read hrn5 resource-owner identities to distinguish live holders from stale PID records."""
import argparse
import json
from pathlib import Path
import runpy

QUERY = r'''import collections,json,pathlib,subprocess
out={'read_only':True,'resources':{}}
for kind in ('ctx','qp'):
 r=subprocess.run(['rdma','-j','resource','show',kind],capture_output=True,text=True,timeout=20)
 assert r.returncode==0,'RDMA resource query failed: '+kind
 rows=json.loads(r.stdout);owners=collections.Counter()
 for row in rows:
  if int(row.get('pid',0))>0 and str(row.get('ifname',row.get('dev','hrn5_'))).startswith('hrn5_'):
   owners[int(row['pid'])]+=1
 detail=[]
 for pid,count in sorted(owners.items()):
  p=pathlib.Path('/proc')/str(pid);item={'pid':pid,'resource_count':count,'alive':p.exists()}
  if p.exists():
   try:
    text=(p/'stat').read_text();parts=text.rsplit(') ',1)[1].split()
    item.update(state=parts[0],name=text.split(' (',1)[1].rsplit(') ',1)[0],start_ticks=parts[19],
                executable_basename=(p/'exe').resolve(strict=True).name)
    item['hrn5_uverbs_handles']=[]
    for fd in (p/'fd').iterdir():
     try:target=str(fd.resolve(strict=True))
     except FileNotFoundError:continue
     if target.startswith('/dev/infiniband/'):item['hrn5_uverbs_handles'].append(pathlib.Path(target).name)
   except FileNotFoundError:item['alive']=False
  detail.append(item)
 out['resources'][kind]={'entries':len(rows),'positive_pid_entries':sum(owners.values()),'owners':detail}
value=json.dumps(out,separators=(',',':'));assert len(value.encode())<14000
print(value)
'''


def main():
    p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
    args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
    assert args['host']=='root@90.90.93.79'
    remote=runpy.run_path(str(Path(__file__).with_name('operator_full_run.py')))['remote']
    result=remote(args['host'],['python3','-'],QUERY.encode(),timeout=80)
    Path('operator-full-rdma-owners.green.log').write_bytes(result.stdout+result.stderr)
    assert result.returncode==0,'RDMA owner inspection failed; local log retained'
    print(result.stdout.decode().strip())


if __name__=='__main__':
    main()
