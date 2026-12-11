"""Locate usable cumulative NIC counters; their values do not identify a particular failed run."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import shutil
import subprocess

CASE=Path('/root/ubx-ep16-urma-ccfe74629aad/bs512-full-rdma31.5-4')
assert (CASE/'task-launch-audit-summary.json').is_file()
relevant=re.compile(r'rdma|roce|retry|retrans|nack|timeout|doorbell|drop|discard|rnr|ecn|cnp|pfc|pause|error|cq_|qp_',re.I)


def command(args):
    executable=shutil.which(args[0])
    if executable is None:return {'available':False}
    try:
        result=subprocess.run([executable,*args[1:]],capture_output=True,text=True,timeout=12)
        return {'available':True,'code':result.returncode,'stdout':result.stdout,'error':result.stderr.strip()[:180]}
    except subprocess.TimeoutExpired:return {'available':True,'error':'query timed out'}


def query(index):
    nic=Path('/sys/class/infiniband')/('hrn5_'+str(index));assert nic.is_dir()
    counters={};unreadable=[]
    for group in ('counters','hw_counters'):
        for path in (nic/'ports/1'/group).glob('*'):
            if not path.is_file():continue
            try:
                value=path.read_text().strip()
                if value.isdecimal():counters[group+'/'+path.name]=int(value)
            except OSError:unreadable.append(path.name)
    netdevs={path.name for path in (nic/'device/net').glob('*')}
    for path in (nic/'ports/1/gid_attrs/ndevs').glob('*'):
        try:name=path.read_text().strip()
        except OSError:continue
        if name:netdevs.add(name)
    assert len(netdevs)<=4
    interfaces=[]
    for name in sorted(netdevs):
        assert re.fullmatch(r'[A-Za-z0-9_.:-]{1,64}',name)
        queried=command(['ethtool','-S',name]);text=queried.pop('stdout','')
        values={}
        for line in text.splitlines():
            match=re.fullmatch(r'\s*([^:]+):\s*(\d+)\s*',line)
            if match and relevant.search(match[1]):values[match[1].strip()]=int(match[2])
        interfaces.append({'netdev':name,'query':queried,'relevant_counter_count':len(values),
                           'nonzero':dict([(key,value) for key,value in values.items() if value][:12])})
    stats=command(['rdma','-j','statistic','show','link',nic.name+'/1']);text=stats.pop('stdout','')
    stat_keys=[]
    if stats.get('code')==0:
        try:
            parsed=json.loads(text)
            stat_keys=sorted({key for row in parsed if isinstance(row,dict) for key in row})[:30]
        except (ValueError,TypeError):stats['parse_error']=True
    return {'nic':nic.name,'sysfs_readable_counter_count':len(counters),'sysfs_unreadable':unreadable,
            'sysfs_nonzero_relevant':dict([(key,value) for key,value in counters.items() if value and relevant.search(key)][:12]),
            'netdevs':interfaces,'rdma_stat_query':stats,'rdma_stat_keys':stat_keys}


with ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(query,range(8)))
devinfo=command(['ibv_devinfo','-d','hrn5_0','-v']);text=devinfo.pop('stdout','')
devinfo['fields']=[line.strip() for line in text.splitlines() if re.match(r'\s*(fw_ver|local_ca_ack_delay|vendor_id|vendor_part_id|active_mtu|max_qp|max_cqe|atomic_cap):',line)][:12]
summary={'host':'root@90.90.93.184','read_only':True,'npu_work_launched':False,
         'counter_scope':'cumulative; not a before/after delta for the failed run','nics':rows,'verbs':devinfo}
(CASE/'nic-counter-availability.json').write_text(json.dumps(summary))
print(json.dumps(summary,separators=(',',':')))
