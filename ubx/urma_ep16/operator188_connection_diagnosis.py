"""只读检查.188完整算子建链失败的日志、端口/GID和当前资源，不重新建链或启动算子。"""
import argparse
import json
from pathlib import Path
import runpy
import subprocess
import sys

REMOTE=r'''import json,pathlib,re,socket,subprocess,sys
assert socket.gethostname()=='root-188'
root=pathlib.Path('/root/ubx-ep16-urma-78ae49aa1f99')
case=root/'operator-full-trial1/groups4-bs512'
out={'read_only':True,'rank_logs':{},'ports':[],'resources':{},'processes':[]}
def read_attribute(path):
    try:return path.read_text().strip()
    except OSError as error:return {'read_error':error.errno}
for rank in range(16):
    path=case/f'rank{rank}.log'
    if not path.is_file():continue
    lines=path.read_text(errors='replace').splitlines()
    names=[line.split('nic=',1)[-1].strip() for line in lines if 'RDMA device rank=' in line]
    errors=[line[-250:] for line in lines if re.search(r'ERROR|failed|mismatch|exception|peer validation',line)]
    selected=[line[-220:] for line in lines if re.search(r'RDMA selected|RDMA AIV',line)]
    row={'nic':names[0] if names else None,'error_count':len(errors)}
    if errors:row['errors']=list(dict.fromkeys(errors))[-2:]
    if rank in (6,7,12,13):row['selected']=selected[-2:]
    out['rank_logs'][str(rank)]=row
for nic in sorted(pathlib.Path('/sys/class/infiniband').iterdir()):
    port=nic/'ports/1';gids=[]
    for index in range(4):
        gid=port/'gids'/str(index);kind=port/'gid_attrs/types'/str(index);net=port/'gid_attrs/ndevs'/str(index)
        if not gid.is_file():continue
        value=read_attribute(gid)
        gids.append({'index':index,'nonzero':bool(value.replace('0','').replace(':','')) if isinstance(value,str) else None,
            'gid_read_error':value.get('read_error') if isinstance(value,dict) else None,
            'type':read_attribute(kind) if kind.is_file() else None,
            'netdev':read_attribute(net) if net.is_file() else None})
    out['ports'].append({'nic':nic.name,'pci':(nic/'device').resolve().name,
        'state':read_attribute(port/'state'),'physical':read_attribute(port/'phys_state'),'gids':gids})
pids=set()
for kind in ('ctx','qp'):
    result=subprocess.run(['rdma','-j','resource','show',kind],capture_output=True,text=True,timeout=20)
    row={'exit_code':result.returncode,'entries':0,'user_owned':0,'states':{}}
    def collect(value):
        if isinstance(value,list):
            for child in value:collect(child)
        elif isinstance(value,dict):
            if 'pid' in value or 'ctxn' in value or 'lqpn' in value:
                row['entries']+=1
                pid=int(value.get('pid',0))
                if pid>0:pids.add(pid);row['user_owned']+=1
                state=str(value.get('state','unknown'));row['states'][state]=row['states'].get(state,0)+1
            for child in value.values():
                if isinstance(child,(list,dict)):collect(child)
    if not result.returncode:collect(json.loads(result.stdout))
    out['resources'][kind]=row
for device in json.loads(sys.argv[1]):
    result=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=10)
    pids.update(int(pid) for pid in re.findall(r'Process id\s*:\s*(\d+)',result.stdout,re.I))
for pid in sorted(pids)[:24]:
    folder=pathlib.Path('/proc')/str(pid)
    try:
        fields=(folder/'stat').read_text().rsplit(') ',1)[1].split()
        out['processes'].append({'pid':pid,'name':(folder/'comm').read_text().strip(),'state':fields[0],
            'ppid':int(fields[1]),'starttime':fields[19],'exe':str((folder/'exe').resolve(strict=True))})
    except (OSError,IndexError,ValueError):pass
print(json.dumps(out,separators=(',',':')))
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args['host']=='root@90.90.93.188'
    folder=Path(__file__).resolve().parent
    inventory=dict(version=1,defaults=dict(user='root',devices=list(range(16)),probe_timeout_seconds=35),
                   environments=[dict(name='server188',host='90.90.93.188')])
    env=Path('server188-connection-env.json');env.write_text(json.dumps(inventory),encoding='utf-8')
    checked=subprocess.run([sys.executable,str(folder/'npu_status_check.py'),str(env)],capture_output=True,timeout=50)
    Path('server188-connection-occupancy.green.log').write_bytes(checked.stdout+checked.stderr)
    npu=json.loads(checked.stdout)
    busy=[device['id'] for row in npu.get('environments',[]) for device in row['devices'] if device['state']=='busy']
    remote=runpy.run_path(str(folder/'operator_full_run.py'))['remote']
    result=remote(args['host'],['python3','-I','-',json.dumps(busy)],REMOTE.encode(),timeout=120)
    Path('server188-connection-diagnosis.green.log').write_bytes(result.stdout+result.stderr)
    assert result.returncode==0,'connection evidence query failed'
    out=dict(read_only=True,npu=npu,connection=json.loads(result.stdout))
    value=json.dumps(out,separators=(',',':'));assert len(value.encode())<11000
    print(value)


if __name__=='__main__':
    main()
