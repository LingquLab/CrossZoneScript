"""Read clock failure boundaries and probe only a self pidfd; no signals or device launches."""
import argparse
import json
from pathlib import Path
import runpy

QUERY=r'''import ctypes,json,os,pathlib,platform,re,signal,sys
root=pathlib.Path(sys.argv[1]);out={'read_only':True,'device_run':False,'logs':[],
 'python':{'version':platform.python_version(),'machine':platform.machine(),
 'pidfd_open':hasattr(os,'pidfd_open'),'pidfd_send_signal':hasattr(signal,'pidfd_send_signal')}}
if platform.machine().lower() in ('x86_64','amd64','aarch64','arm64'):
 libc=ctypes.CDLL(None,use_errno=True);libc.syscall.restype=ctypes.c_long
 fd=libc.syscall(ctypes.c_long(434),ctypes.c_int(os.getpid()),ctypes.c_uint(0))
 out['python']['self_pidfd_open_ok']=fd>=0
 if fd>=0:os.close(fd)
 else:out['python']['self_pidfd_errno']=ctypes.get_errno()
clock=root.parent/'ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79'
p=clock/'clock-source/.ubx-clock-revision'
out['clock_source_revision']=p.read_text().strip() if p.is_file() else None
for trial in ('trial51203','trial51206','trial51210'):
 for rank in (0,15):
  path=root/('operator-full-'+trial+'-clock')/'clock-calibration'/('local'+str(rank)+'.log')
  item={'trial':trial,'rank':rank,'found':path.is_file()}
  if path.is_file():
   with path.open('rb') as src:
    first=src.read(2048);src.seek(max(0,path.stat().st_size-4096));last=src.read(4096)
   lines=first.decode(errors='replace').splitlines()[:2]+last.decode(errors='replace').splitlines()[-4:]
   item.update(bytes=path.stat().st_size,boundaries=list(dict.fromkeys(re.sub(r'[\x00-\x1f\x7f]',' ',s)[-300:] for s in lines)))
  out['logs'].append(item)
value=json.dumps(out,separators=(',',':'));assert len(value.encode())<15000
print(value)
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args=={'host':'root@90.90.93.79'}
    remote=runpy.run_path(str(Path(__file__).with_name('operator_full_run.py')))['remote']
    result=remote(args['host'],['python3','-','/root/ubx-ep16-urma-d595cca85ba8'],QUERY.encode(),timeout=60)
    Path('operator-full-clock-failure-detail.green.log').write_bytes(result.stdout+result.stderr)
    assert result.returncode==0,'clock saved detail query failed; no workload launched'
    print(json.dumps(json.loads(result.stdout),separators=(',',':')))


if __name__=='__main__':main()
