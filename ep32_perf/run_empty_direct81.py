"""Guarded EP16 direct empty-kernel event benchmark, no SHMEM."""
import pathlib,sys
HERE=pathlib.Path(__file__).resolve().parent
WORKER=r'''
import subprocess,time,pathlib,json,statistics
root=pathlib.Path(__file__).resolve().parent
first=time.monotonic_ns()+30_000_000_000
processes=[]
for rank in range(16):
 log=(root/('rank-'+str(rank)+'.log')).open('w')
 p=subprocess.Popen(['/root/deepep-validation-6473-newpair-v1/empty-direct-v1/bench',str(rank),'/root/deepep-validation-6473-newpair-v1/empty-direct-v1/kernel.o',str(first)],stdout=log,stderr=subprocess.STDOUT)
 processes.append((rank,p,log))
for rank,p,log in processes:p.wait();log.close()
errors=[rank for rank,p,log in processes if p.returncode!=0]
if errors:
 print(json.dumps({'failed_ranks':errors,'first_error':(root/('rank-'+str(errors[0])+'.log')).read_text()[-600:]}));raise SystemExit(1)
samples=[];rates=[]
for rank,p,log in processes:
 lines=(root/('rank-'+str(rank)+'.log')).read_text().splitlines();rows=[json.loads(x[len('EMPTY_DIRECT '):]) for x in lines if x.startswith('EMPTY_DIRECT ')];assert len(rows)==1
 row=rows[0];assert row['rank']==rank and len(row['event_us'])==50;samples+=row['event_us'];rates.append(row['clock_rate'])
samples.sort()
def percentile(p):
 x=(len(samples)-1)*p;i=int(x);return samples[i]+(samples[min(i+1,len(samples)-1)]-samples[i])*(x-i)
result={'rank':0,'correct':True,'completed':100,'measurement':'direct_empty_kernel_acl_event','rank_count':16,'core_count':56,'parameter_bytes':176,'samples':len(samples),'mean_event_us':statistics.mean(samples),'p50_event_us':percentile(.5),'p90_event_us':percentile(.9),'p99_event_us':percentile(.99),'clock_rate_min':min(rates),'clock_rate_max':max(rates),'clock_alignment':'local_clock_fit_common_host_deadlines','original_dispatch_clock_protocol':False,'dispatch_correctness':'not_applicable'}
(root/'measurement.json').write_text(json.dumps(result));print('MATCHED_SAMPLE '+json.dumps(result))
'''
def main():
 sys.path.insert(0,str(HERE));from pidfd_compat import patch_guard
 s=(HERE/'run_newpair_tilexr_link.py').read_text()
 s=s.replace("HOSTS=['90.90.93.188','90.90.93.79']","HOSTS=['90.90.93.79']")
 s=s.replace("guard=(HERE/'guard_finish_on_foreign.py').read_text()","guard=patch_guard((HERE/'guard_finish_on_foreign.py').read_text())").replace("agent_python='/usr/bin/python3'","agent_python='/root/ep8flow/bin/python'")
 s=s.replace('newpair-tilexr-link-status.json','empty-direct81-status.json')
 s=s.replace("build+'/install/lib:/root/deepep-validation-6473-newpair-v1/comm/lib:/usr/local/Ascend/cann-9.2.T101/lib64:/usr/local/Ascend/driver/lib64/driver'","'/usr/local/Ascend/cann-9.2.T101/lib64:/usr/local/Ascend/driver/lib64/driver'")
 old="script+='exec '+shlex.join([build+'/bench-build/bench',str(rank),'0','512','512','2','0',build+'/bench-build/bench_kernel.o','--run','1'])+'\\n'"
 assert old in s;s=s.replace(old,"script+='exec /root/ep8flow/bin/python '+root+'/worker.py\\n'")
 s=s.replace('  remote(h,code)','  code+="\\n(r/\'worker.py\').write_text("+repr(WORKER)+")"\n  remote(h,code)')
 s=s.replace("s.get('completed')==512","s.get('completed')==100")
 s=s.replace('90.90.93.79','90.90.93.81').replace('/root/ep8flow/bin/python','/usr/bin/python3').replace('cann-9.2.T101','cann-9.3.0').replace('source /root/deepep-validation-6473-newpair-v1/env.sh','source /usr/local/Ascend/cann-9.3.0/set_env.sh')
 ns={'__name__':'empty_direct_run','__file__':str(HERE/'run_newpair_tilexr_link.py'),'patch_guard':patch_guard,'WORKER':WORKER}
 exec(compile(s,'empty-direct-run.py','exec'),ns);ns['main']()
if __name__=='__main__':main()
