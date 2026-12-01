import pathlib,json,os,time,hashlib
r=pathlib.Path(RUN_ROOT);cache=('EP_JIT_CACHE_DIR='+str(r/'jit-cache')).encode();start=time.monotonic();workers={};compilers=[];maps=set()
summary={'utc_epoch':time.time(),'worker_count':0,'workers':[],'compiler_commands':[],'mapped_providers':[],'observation_status':'NO_SAMPLE_YET'}
while time.monotonic()-start<2800 and not (r/'sampler.stop').exists():
 for p in pathlib.Path('/proc').iterdir():
  if not p.name.isdigit() or int(p.name)==os.getpid():continue
  try:
   env=(p/'environ').read_bytes().split(b'\0')
   if cache not in env:continue
   cmd=(p/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace');stat=(p/'stat').read_text().rsplit(')',1)[1].split();tick=int(stat[19])
   if 'spawn_main' in cmd and '--multiprocessing-fork' in cmd:
    key=p.name+':'+str(tick);soft=next(line.split()[3] for line in (p/'limits').read_text().splitlines() if line.startswith('Max open files'))
    workers.setdefault(key,{'pid':int(p.name),'start_ticks':tick,'first_seen_wall':time.time(),'soft_nofile':int(soft)})
    for line in (p/'maps').read_text().splitlines():
     path=line.split()[-1]
     if path.startswith('/') and pathlib.Path(path).name in ('libhcomm.so','libshmem.so','libshmem_utils.so','libruntime.so'):maps.add(path)
   if 'bisheng' in cmd:
    try:exe=str((p/'exe').resolve())
    except OSError:exe=''
    record={'exe':exe,'command':cmd[:6000]}
    if record not in compilers and len(compilers)<6:compilers.append(record)
  except (OSError,ValueError,IndexError,StopIteration):pass
 summary={'utc_epoch':time.time(),'worker_count':len(workers),'workers':list(workers.values()),'compiler_commands':compilers,'mapped_providers':sorted(maps),'note':'read-only process sampling; guard ownership is unchanged'}
 (r/'sampler-summary.json').write_text(json.dumps(summary));time.sleep(2)
print(json.dumps(summary))
