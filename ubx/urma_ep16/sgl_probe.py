"""Build-pinned .84 minimal EP16 three-SGE URMA probe; no full Dispatch launch."""
import argparse,json,os,re,shlex,shutil,subprocess
from pathlib import Path

REMOTE=r'''
import json,os,pathlib,subprocess,sys,threading,time
root=pathlib.Path(sys.argv[1]);revision=sys.argv[2];port=int(sys.argv[3]);probe=root/'dispatch-build/ubx_dispatch_ep16_urma_sge_probe'
assert (root/'build-revision').read_text().strip()==revision and (root/'build-status.txt').read_text().strip()=='complete 0'
assert probe.is_file()
sys.path.insert(0,str(root/'source/dispatch/dispatch-release/tests/hardware'))
from control_plane import Gate,Handler,Server
run=str(port);server=Server(('127.0.0.1',port),Handler);server.gate=Gate(run,nodes=16)
thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
env=os.environ.copy();env['TILEXR_ENABLE_IPC']='1';env['TILEXR_ENABLE_UDMA']='1';env['TILEXR_UDMA_USE_PEER_MEM']='0'
rootinfo_candidates=[
  '/root/ubx-ep16-urma-184-topology/same_zone_across_4p-rootinfo.json',
  '/root/ubx-ep16-urma-84-topology/same_zone_across_4p-rootinfo.json',
  '/root/ubx-urma-bandwidth-397a33d9c9fe/same_zone_across_4p-rootinfo.json',
]
rootinfo=next((p for p in rootinfo_candidates if pathlib.Path(p).is_file()),None)
assert rootinfo,rootinfo_candidates
env['TILEXR_UDMA_ROOTINFO_PATH']=rootinfo
env['TILEXR_UDMA_QP_ROUTE_SPEC']=','.join(['port_count:4','port_count:4','local_peer_xor:1','local_peer_xor:2','local_peer_xor:3']*4)
env['TILEXR_COMM_ID']='127.0.0.1:'+str(port+40)
workers=[]
try:
  for rank in range(16):
    workers.append(subprocess.Popen([str(probe),str(rank),str(rank),str(port),str(root/'dispatch-build/ubx_dispatch_ep16.o')],env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True))
  deadline=time.monotonic()+300
  while time.monotonic()<deadline:
    statuses=[w.poll() for w in workers]
    if all(s==0 for s in statuses):break
    if any(s not in (None,0) for s in statuses):raise RuntimeError('probe workers failed: '+str(statuses))
    time.sleep(.2)
  else: raise TimeoutError('probe workers timed out')
  output='\n'.join(w.stdout.read()[-500:] for w in workers)
  assert output.count('three-SGE URMA probe PASS')==16,output
finally:
  server.gate.abort('probe complete');server.shutdown();thread.join()
print(json.dumps({'passed':True,'revision':revision,'ranks':16,'wqe_sge_count':3,'wqe_bytes':128,'output_checks':'hidden/weights/flag and one CQE per rank'},separators=(',',':')))
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    revision=args['revision'];assert re.fullmatch('[a-f0-9]{40}',revision)
    host=args.get('host','root@90.90.93.84');assert host in ('root@90.90.93.84','root@90.90.93.184')
    root='/root/ubx-ep16-urma-'+revision[:12]
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh')
    port=47000+(int(revision[:4],16)%1000)
    command=['bash','-lc',"source /usr/local/Ascend/cann-9.2.T101/set_env.sh >/dev/null 2>&1; export LD_LIBRARY_PATH="+shlex.quote(root+'/runtime-install/lib:'+root+'/runtime-install/lib64:'+root+'/dispatch-build')+':"${LD_LIBRARY_PATH:-}"; exec '+shlex.join(['python3','-',root,revision,str(port)])]
    result=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',host,shlex.join(command)],input=REMOTE.encode(),capture_output=True,timeout=380)
    Path('urma-ep16-sgl-probe.green.log').write_bytes(result.stdout+result.stderr)
    if result.returncode:raise RuntimeError('SGL probe failed; evidence retained in urma-ep16-sgl-probe.green.log')
    print(result.stdout.decode().strip())


if __name__=='__main__':main()
