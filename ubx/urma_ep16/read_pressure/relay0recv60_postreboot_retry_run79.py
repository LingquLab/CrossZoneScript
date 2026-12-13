"""Run the already-built pinned candidate on server79-afterbaseline, retaining full logs locally."""
import argparse,json,os,shlex,subprocess
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--args-file',required=True);a=p.parse_args()
c=json.loads(Path(a.args_file).read_text());assert c['host']=='root@90.90.93.79'
assert c['revision']=='416c2a3473c500fe40fb096ee57807ba634ab1c3'
assert (c['bs'],c['rdma_percent'])==(512,27.5)
c['doorbell_profile']=True
c['case_label']='bs512-full-nda27p5-urma-vector-prefilter-relay0recv60-freshboot-3'
work=Path('relay0recv60-server79-postreboot-retry-evidence');assert not work.exists();work.mkdir()
ssh=str(Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe')
source=Path(__file__).resolve().parent.parent/'cleanup_relay0recv20_scatter79.py'
payload=source.read_bytes();assert len(payload)<32000
clean=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',c['host'],'python3 - current416-relay0recv60-postreboot-clean79-3'],input=payload,capture_output=True,timeout=180)
(work/'cleanup.stdout').write_bytes(clean.stdout);(work/'cleanup.stderr').write_bytes(clean.stderr)
if clean.returncode:
 print(json.dumps({'test_launched':False,'phase':'cleanup','receipt':json.loads(clean.stdout) if clean.stdout else None,'error':clean.stderr.decode(errors='replace')[-500:]}));raise SystemExit(10)
root='/root/ubx-ep16-urma-'+c['revision'][:12]
setup='set -e\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null 2>&1\n'
setup+='export LD_LIBRARY_PATH='+shlex.quote(root+'/runtime-install/lib:'+root+'/runtime-install/lib64:'+root+'/dispatch-build')+':"${LD_LIBRARY_PATH:-}"\n'
setup+='exec '+shlex.join(['python3','-',json.dumps(c,separators=(',',':'))])+'\n'
ssh=str(Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe')
s=Path(__file__).with_name('relay0recv60_postreboot_retry_remote79.py').read_bytes();assert len(s)<32000
r=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',c['host'],shlex.join(['bash','-lc',setup])],input=s,capture_output=True,timeout=1250)
(work/'remote.stdout').write_bytes(r.stdout);(work/'remote.stderr').write_bytes(r.stderr)
try:d=json.loads(r.stdout)
except ValueError:d={'phase':'runner','test_passed':False,'error':r.stderr.decode(errors='replace')[-700:]}
keys=('host','revision','bs','test_passed','boot_id','phase','error','warmup','measured','rdma_percent','verified_rounds_per_rank','worker_errors','coordinator_errors','invalid_round_records','evidence','provenance','rank_mean_us','round_rank_max_mean_us','round_rank_max_p95_us','trace','trace_sha256','route_sha256','urma_relay_quiet_us','urma_receiver_quiet_us','quiet_analysis','occupancy_observations')
out={k:d[k] for k in keys if k in d};out['remote_exit']=r.returncode;out['green_evidence']=str(work)
remote_trace=root+'/'+c['case_label']+'/dispatch.last.trace.json'
probe='import pathlib;print(int(pathlib.Path('+repr(remote_trace)+').is_file()))'
check=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12',c['host'],'python3 -'],input=probe.encode(),capture_output=True,timeout=30)
out['trace_download']={'downloaded':False,'reason':'trace existence check failed'}
if check.returncode==0 and check.stdout.strip()==b'1':
 target=Path('D:/ChenBohao/09-Tackle/01-BUX-disp-comb/result-trace/server79/416c2a3/bs512-nda27p5-relay0recv60-freshboot-3.trace.json')
 target.parent.mkdir(parents=True,exist_ok=True)
 assert not target.exists(),'do not overwrite a previous trace'
 partial=target.with_suffix('.json.part')
 scp=str(Path(ssh).with_name('scp.exe'))
 copied=subprocess.run([scp,'-X','buffer=16384','-X','nrequests=1','-o','BatchMode=yes','-o','ConnectTimeout=12',c['host']+':'+remote_trace,str(partial)],capture_output=True,timeout=240)
 (work/'trace-download.log').write_bytes(copied.stdout+copied.stderr)
 if copied.returncode==0:
  partial.replace(target);out['trace_download']={'downloaded':True,'local_trace':str(target),'bytes':target.stat().st_size,'hash_checked':False,'sftp_read_bytes':16384}
 else:out['trace_download']={'downloaded':False,'reason':'scp failed; partial file retained'}
elif check.returncode==0:
 out['trace_download']={'downloaded':False,'reason':'trace not generated'}
s=json.dumps(out);assert len(s.encode())<14000
print(s)
raise SystemExit(0 if r.returncode==0 and d.get('test_passed') else 10)
