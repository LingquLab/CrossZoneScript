"""Extract saved profiler tail task durations, excluding warmup and barrier tasks."""
import pathlib,csv,json,collections,statistics,math
R=pathlib.Path('/root/tilexr-build-validation/ep16-direct-first-deepep-input-76f1b450b7c7-host79-v2');D=R/'core-total'
def percentile(a,p):
 a=sorted(a);i=(len(a)-1)*p;lo=int(i);return a[lo]+(a[min(lo+1,len(a)-1)]-a[lo])*(i-lo)
def summary(values):return {'samples':len(values),'mean_us':statistics.mean(values),'p50_us':percentile(values,.5),'p99_us':percentile(values,.99),'min_us':min(values),'max_us':max(values)}
data=collections.defaultdict(list);ops=collections.defaultdict(list)
for path in (D/'msprof').rglob('task_time_*.csv'):
 for row in csv.DictReader(path.open()):
  if row['kernel_name']=='ubx_dispatch_core_total':data[int(row['Device_id'])].append((float(row['task_start(us)']),float(row['task_time(us)']),row['stream_id'],row['task_id']))
for path in (D/'msprof').rglob('op_summary_*.csv'):
 for row in csv.DictReader(path.open()):
  if row['Op Name']=='ubx_dispatch_core_total':ops[int(row['Device_id'])].append(row)
assert sorted(data)==list(range(16)) and sorted(ops)==list(range(16))
rows=[];pooled=[];counters=collections.defaultdict(list)
for device in range(16):
 tasks=sorted(data[device]);oprows=sorted(ops[device],key=lambda x:float(x['Task Start Time(us)']));assert len(tasks)==len(oprows)==60
 assert all(abs(t-float(o['Task Start Time(us)']))<.01 and abs(v-float(o['Task Duration(us)']))<.001 and stream==o['Stream ID'] and task==o['Task ID'] for (t,v,stream,task),o in zip(tasks,oprows))
 values=[v for _,v,_,_ in tasks[10:]];pooled.extend(values);rows.append({'device':device,**summary(values),'warmup_first_us':tasks[0][1]})
 for o in oprows[10:]:
  for key in ['aiv_time(us)','aiv_scalar_time(us)','aiv_mte2_time(us)','aiv_mte3_time(us)','aiv_icache_miss_rate']:
   counters[key].append(float(o[key]))
r={'status':'SAVED_TASK_DURATION_EXTRACTED','kernel_name':'ubx_dispatch_core_total','devices':16,'warmup_per_device':10,'measured_per_device':50,'task_time_op_summary_agree':True,'pooled':summary(pooled),'slowest_device_mean_us':max(x['mean_us'] for x in rows),'per_device':rows,'counter_means':{k:statistics.mean(v) for k,v in counters.items()},'logical_sha256':'53c4d760eeed2dcb56bbc94748707b0907dd353539cf262bc428dabc82460de9','limits':'msprof task duration, includes reference core-total instrumentation and in-kernel AIV round sync; separate RoundBarrier excluded; independent launches differ from DeepEP aligned graph replay; performance-counter collection may perturb timing; no claim of equal measurement overhead','evidence':str(D),'no_device_launch':True}
(D/'task-duration-summary.json').write_text(json.dumps(r,indent=2));print(json.dumps(r,separators=(',',':')))
